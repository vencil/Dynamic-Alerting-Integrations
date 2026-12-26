package main

// ADR-207 §Decision item 7: with -own-shards the exporter binary is the
// chart's shard-owner init container. It adds the pod's ReplicaSet to the
// ownerReferences of every shard the pod mounts, so the garbage collector
// removes a shard once no retained ReplicaSet owns it. Server-side apply with
// one field manager per ReplicaSet: owners accumulate, the same ReplicaSet
// twice is one owner, and the deploy step's re-apply of a shard keeps them.
//
// It never fails the pod: what it could not do it logs and writes to the
// -shard-owner-status file, which the exporter container serves as
// da_shard_owner_unowned_shards (shard_owner_status.go).

import (
	"bytes"
	"context"
	"crypto/tls"
	"crypto/x509"
	"encoding/json"
	"flag"
	"fmt"
	"io"
	"log"
	"net"
	"net/http"
	"net/url"
	"os"
	"path/filepath"
	"strings"
	"time"
)

const (
	serviceAccountDir     = "/var/run/secrets/kubernetes.io/serviceaccount"
	shardOwnerCallTimeout = 10 * time.Second
	shardOwnerTries       = 3
	shardOwnerRetryDelay  = 2 * time.Second
	// The whole run's limit: the pod waits for it, whatever the number of
	// shards. A shard not reached by then counts as unowned.
	shardOwnerTotalTimeout = 2 * time.Minute
)

// shardOwner makes the init container's two API calls.
type shardOwner struct {
	base, token, namespace string
	client                 *http.Client
	retryDelay             time.Duration
	tries                  int
	logger                 *log.Logger
}

// newInClusterShardOwner reads the API server's address from the environment
// kubelet sets and the credentials from saDir. No proxy: the API server is
// in-cluster, and a proxy would be handed the token's connection. No
// redirects: the token goes to that address only.
func newInClusterShardOwner(saDir string, logger *log.Logger) (*shardOwner, error) {
	host, port := os.Getenv("KUBERNETES_SERVICE_HOST"), os.Getenv("KUBERNETES_SERVICE_PORT")
	if host == "" || port == "" {
		return nil, fmt.Errorf("KUBERNETES_SERVICE_HOST / KUBERNETES_SERVICE_PORT not set")
	}
	var files [3]string
	for i, name := range []string{"token", "namespace", "ca.crt"} {
		b, err := os.ReadFile(filepath.Join(saDir, name)) // #nosec G304 -- the fixed service account mount
		if err != nil {
			return nil, err
		}
		files[i] = strings.TrimSpace(string(b))
	}
	roots := x509.NewCertPool()
	if !roots.AppendCertsFromPEM([]byte(files[2])) {
		return nil, fmt.Errorf("%s/ca.crt holds no certificate", saDir)
	}
	return &shardOwner{
		base: "https://" + net.JoinHostPort(host, port), token: files[0], namespace: files[1],
		client: &http.Client{
			Transport:     &http.Transport{TLSClientConfig: &tls.Config{RootCAs: roots, MinVersion: tls.VersionTLS12}},
			CheckRedirect: func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse },
		},
		retryDelay: shardOwnerRetryDelay, tries: shardOwnerTries, logger: logger,
	}, nil
}

// call makes one API request, tried s.tries times; the error is the last
// try's. Once one call has failed every try the rest are tried once: a
// failure that outlasts the retries (a refusal by the Role, an API server out
// of reach) is not transient, and pod start would wait minutes on it.
func (s *shardOwner) call(ctx context.Context, method, path, contentType string, body []byte) ([]byte, error) {
	for n := 1; ; n++ {
		out, err := s.once(ctx, method, path, contentType, body)
		if err == nil {
			return out, nil
		}
		if n >= s.tries || ctx.Err() != nil {
			s.tries = 1
			return nil, err
		}
		time.Sleep(s.retryDelay)
	}
}

func (s *shardOwner) once(ctx context.Context, method, path, contentType string, body []byte) ([]byte, error) {
	ctx, cancel := context.WithTimeout(ctx, shardOwnerCallTimeout)
	defer cancel()
	req, err := http.NewRequestWithContext(ctx, method, s.base+path, bytes.NewReader(body))
	if err != nil {
		return nil, err
	}
	req.Header.Set("Authorization", "Bearer "+s.token)
	req.Header.Set("Accept", "application/json")
	req.Header.Set("User-Agent", "threshold-exporter-shard-owner")
	if contentType != "" {
		req.Header.Set("Content-Type", contentType)
	}
	resp, err := s.client.Do(req)
	if err != nil {
		return nil, err
	}
	defer func() { _ = resp.Body.Close() }()
	out, err := io.ReadAll(io.LimitReader(resp.Body, 4<<20))
	if err != nil {
		return nil, err
	}
	if resp.StatusCode/100 != 2 {
		var st struct {
			Message string `json:"message"`
		}
		if _ = json.Unmarshal(out, &st); st.Message == "" { // a proxy's answer, not the API server's
			st.Message = string(out[:min(len(out), 500)])
		}
		return nil, fmt.Errorf("%s: %s", resp.Status, st.Message)
	}
	return out, nil
}

func (s *shardOwner) replicaSetUID(ctx context.Context, rs string) (string, error) {
	out, err := s.call(ctx, http.MethodGet, "/apis/apps/v1/namespaces/"+url.PathEscape(s.namespace)+"/replicasets/"+url.PathEscape(rs), "", nil)
	if err != nil {
		return "", err
	}
	var obj struct {
		Metadata struct {
			UID string `json:"uid"`
		} `json:"metadata"`
	}
	if err := json.Unmarshal(out, &obj); err != nil {
		return "", fmt.Errorf("the API server's answer is not JSON: %w", err)
	}
	if obj.Metadata.UID == "" {
		return "", fmt.Errorf("the API server's answer holds no uid")
	}
	return obj.Metadata.UID, nil
}

// own is `kubectl apply --server-side` (no --force-conflicts) of the owner
// reference alone: the shard is immutable, its data is the deploy step's.
func (s *shardOwner) own(ctx context.Context, shard, rs, uid string) error {
	body, err := json.Marshal(map[string]any{
		"apiVersion": "v1", "kind": "ConfigMap",
		"metadata": map[string]any{"name": shard, "ownerReferences": []map[string]string{
			{"apiVersion": "apps/v1", "kind": "ReplicaSet", "name": rs, "uid": uid},
		}},
	})
	if err != nil {
		return err
	}
	q := url.Values{"fieldManager": {"da-shard-owner-" + uid}, "fieldValidation": {"Strict"}, "force": {"false"}}
	_, err = s.call(ctx, http.MethodPatch, "/api/v1/namespaces/"+url.PathEscape(s.namespace)+"/configmaps/"+url.PathEscape(shard)+"?"+q.Encode(),
		"application/apply-patch+yaml", body)
	return err
}

// run returns the number of shards rs does not own: all of them when the
// ReplicaSet could not be read.
func (s *shardOwner) run(ctx context.Context, rs string, shards []string) int {
	uid, err := s.replicaSetUID(ctx, rs)
	if err != nil {
		s.logger.Printf("shard-owner: cannot read ReplicaSet %s: %v; it does not own this pod's shards, so a rollback to it may find one missing", rs, err)
		return len(shards)
	}
	unowned := 0
	for _, shard := range shards {
		if err := s.own(ctx, shard, rs, uid); err != nil {
			unowned++
			s.logger.Printf("shard-owner: could not add owner %s to %s: %v; a rollback to it may find it missing", rs, shard, err)
		}
	}
	if unowned == 0 {
		s.logger.Printf("shard-owner: %s owns every listed shard", rs)
	}
	return unowned
}

// ownShards is the init container: it owns, writes the status file and
// returns; every failure is logged only.
func ownShards(saDir, rs string, shards []string, statusPath string, logger *log.Logger) {
	unowned := len(shards)
	if s, err := newInClusterShardOwner(saDir, logger); err != nil {
		logger.Printf("shard-owner: %v; ReplicaSet %s does not own this pod's shards", err, rs)
	} else {
		ctx, cancel := context.WithTimeout(context.Background(), shardOwnerTotalTimeout)
		defer cancel()
		unowned = s.run(ctx, rs, shards)
	}
	if err := writeShardOwnerStatus(statusPath, unowned, rs); err != nil {
		logger.Printf("shard-owner: %v; the exporter reads %d", err, shardOwnerStatusUnreadable)
	}
}

// writeShardOwnerStatus writes what readShardOwnerStatus reads, whole (a
// temporary file renamed over it).
func writeShardOwnerStatus(path string, unowned int, rs string) error {
	tmp := path + ".tmp"
	if err := os.WriteFile(tmp, []byte(fmt.Sprintf("%d %s\n", unowned, rs)), 0o644); err != nil { // #nosec G306 -- the exporter container reads it
		return err
	}
	return os.Rename(tmp, path)
}

// flagGiven says whether the command line names the flag, whatever its value.
func flagGiven(fs *flag.FlagSet, name string) bool {
	given := false
	fs.Visit(func(f *flag.Flag) { given = given || f.Name == name })
	return given
}
