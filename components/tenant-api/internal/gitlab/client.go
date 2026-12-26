// Package gitlab provides a minimal GitLab REST API client for MR-based write-back.
//
// Design (ADR-301):
//   - MR-based write-back mode creates GitLab Merge Requests instead of direct commits.
//   - Uses project/group access token or personal access token for authentication.
//   - Only wraps the endpoints needed: create branch, create MR, list MRs.
//   - Mirrors the github.Client interface via platform.Client.
package gitlab

import (
	"encoding/json"
	"errors"
	"fmt"
	"log/slog"
	"net/http"
	"net/url"
	"strings"
	"time"

	"github.com/vencil/tenant-api/internal/platform"
)

// Compile-time interface assertion: *Client implements platform.Client.
var _ platform.Client = (*Client)(nil)

// Client wraps the GitLab REST API v4 for MR operations.
type Client struct {
	projectPath  string // URL-encoded project path or numeric ID
	targetBranch string
	// transport's BaseURL defaults to "https://gitlab.com", configurable for
	// self-hosted GitLab via SetBaseURL.
	transport *platform.ForgeTransport
	// staleBranchWaits are the pauses before CreatePR asks again when GitLab
	// does not see the branch yet (see createMR).
	staleBranchWaits []time.Duration
}

// defaultStaleBranchWaits add up to 7.5s: longer than GitLab's job normally takes
// to run, short enough that a write whose push was quick still answers within the
// server's default 30s write timeout. A GitLab whose job queue is further behind
// than this still refuses the write.
var defaultStaleBranchWaits = []time.Duration{
	500 * time.Millisecond, time.Second, 2 * time.Second, 4 * time.Second,
}

// NewClient creates a GitLab API client.
// token is a project/group access token or personal access token with api scope.
// projectPath is "group/project" or a numeric project ID.
// targetBranch is the target branch for MRs (typically "main").
func NewClient(token, projectPath, targetBranch string) (*Client, error) {
	if projectPath == "" {
		return nil, fmt.Errorf("project path or ID is required")
	}
	if targetBranch == "" {
		targetBranch = "main"
	}
	return &Client{
		projectPath:  projectPath,
		targetBranch: targetBranch,
		transport: platform.NewForgeTransport("GitLab", "https://gitlab.com", func(h http.Header) {
			h.Set("PRIVATE-TOKEN", token)
		}),
		staleBranchWaits: defaultStaleBranchWaits,
	}, nil
}

// SetBaseURL overrides the GitLab instance URL (for self-hosted GitLab).
func (c *Client) SetBaseURL(u string) {
	c.transport.BaseURL = strings.TrimRight(u, "/")
}

// ProviderName returns "GitLab".
func (c *Client) ProviderName() string { return "GitLab" }

// ValidateToken checks if the token has valid permissions by calling /user.
func (c *Client) ValidateToken() error {
	_, err := c.doRequest("GET", "/api/v4/user", nil)
	if err != nil {
		return fmt.Errorf("token validation failed: %w", err)
	}
	return nil
}

// projectAPI returns the URL-encoded project path for API calls.
func (c *Client) projectAPI() string {
	return url.PathEscape(c.projectPath)
}

// CreatePR creates a merge request and returns its metadata as a platform.PRInfo.
func (c *Client) CreatePR(title, body, sourceBranch string, labels []string) (*platform.PRInfo, error) {
	payload := map[string]interface{}{
		"source_branch": sourceBranch,
		"target_branch": c.targetBranch,
		"title":         title,
		"description":   body,
	}
	if len(labels) > 0 {
		// GitLab API v4 accepts labels as a comma-separated string or array.
		// Use array form for clarity and to avoid issues with labels containing commas.
		payload["labels"] = labels
	}

	resp, err := c.createMR(payload)
	if err != nil {
		return nil, fmt.Errorf("create MR: %w", err)
	}

	var mr struct {
		IID          int    `json:"iid"`
		WebURL       string `json:"web_url"`
		State        string `json:"state"`
		Title        string `json:"title"`
		SourceBranch string `json:"source_branch"`
		CreatedAt    string `json:"created_at"`
	}
	if err := json.Unmarshal(resp, &mr); err != nil {
		return nil, fmt.Errorf("parse MR response: %w", err)
	}

	return &platform.PRInfo{
		Number:    mr.IID,
		WebURL:    mr.WebURL,
		State:     normalizeState(mr.State),
		Title:     mr.Title,
		HeadRef:   mr.SourceBranch,
		CreatedAt: mr.CreatedAt,
	}, nil
}

// createMR posts the merge request, and posts it again while GitLab answers that
// the source branch does not exist. The caller has pushed that branch already,
// but since GitLab 19 (18.11 with a feature flag on) the API checks it against a
// cached branch list, and that list is refreshed by a background job after the
// push: until the job has run, a new branch can be missing from it. A refusal
// means no MR was created, so asking again cannot create two.
func (c *Client) createMR(payload map[string]interface{}) ([]byte, error) {
	path := fmt.Sprintf("/api/v4/projects/%s/merge_requests", c.projectAPI())
	for _, wait := range c.staleBranchWaits {
		resp, err := c.doRequest("POST", path, payload)
		if !sourceBranchUnseen(resp, err) {
			return resp, err
		}
		time.Sleep(wait)
	}
	return c.doRequest("POST", path, payload)
}

// sourceBranchUnseen reports whether GitLab refused an MR over its source branch
// alone. It reads the field name, not the message, which GitLab translates. A
// refusal that also names the target branch is a wrong setting, not a stale list.
func sourceBranchUnseen(body []byte, err error) bool {
	var api *platform.APIError
	if !errors.As(err, &api) || api.StatusCode != http.StatusBadRequest {
		return false
	}
	var refusal struct {
		Message map[string]json.RawMessage `json:"message"`
	}
	if json.Unmarshal(body, &refusal) != nil {
		return false
	}
	_, source := refusal.Message["source_branch"]
	return source && len(refusal.Message) == 1
}

// ListOpenPRs returns all open MRs created by tenant-api (filtered by source branch prefix).
// Handles pagination to support projects with >100 open MRs.
func (c *Client) ListOpenPRs() ([]platform.PRInfo, error) {
	var result []platform.PRInfo

	page := 1
	for {
		resp, err := c.doRequest("GET",
			fmt.Sprintf("/api/v4/projects/%s/merge_requests?state=opened&per_page=100&page=%d", c.projectAPI(), page), nil)
		if err != nil {
			return nil, fmt.Errorf("list MRs: %w", err)
		}

		var mrs []struct {
			IID          int    `json:"iid"`
			WebURL       string `json:"web_url"`
			State        string `json:"state"`
			Title        string `json:"title"`
			SourceBranch string `json:"source_branch"`
			CreatedAt    string `json:"created_at"`
			// detailed_merge_status (GitLab 15.6+) is returned in the list-MR
			// response — no extra request needed (#646). "mergeable" / "ci_*" /
			// "checking" mean clean; "broken_status" / "conflict" mean conflict.
			DetailedMergeStatus string `json:"detailed_merge_status"`
		}
		if err := json.Unmarshal(resp, &mrs); err != nil {
			return nil, fmt.Errorf("parse MRs: %w", err)
		}

		for _, mr := range mrs {
			// Only include MRs created by tenant-api (branch prefix: tenant-api/)
			if !strings.HasPrefix(mr.SourceBranch, platform.BranchPrefix) {
				continue
			}
			info := platform.PRInfo{
				Number:    mr.IID,
				WebURL:    mr.WebURL,
				State:     normalizeState(mr.State),
				Title:     mr.Title,
				HeadRef:   mr.SourceBranch,
				CreatedAt: mr.CreatedAt,
				Mergeable: mergeableFromGitLab(mr.DetailedMergeStatus),
			}
			// tenant-api/{tenantID}/{timestamp}; "" for a batch branch (#3123).
			info.TenantID = platform.TenantIDFromBranch(mr.SourceBranch)
			result = append(result, info)
		}

		// GitLab returns fewer items than per_page when on the last page
		if len(mrs) < 100 {
			break
		}
		page++

		// Safety limit: platform.MaxListPages pages × 100 MRs.
		if page > platform.MaxListPages {
			slog.Warn("gitlab MR pagination hit safety limit",
				"page", page, "collected", len(result))
			break
		}
	}

	return result, nil
}

// normalizeState maps provider-specific MR states to platform-neutral values.
// GitLab uses "opened" while GitHub uses "open". We normalize to "open".
func normalizeState(state string) string {
	if state == "opened" {
		return "open"
	}
	return state
}

// mergeableFromGitLab maps GitLab's detailed_merge_status to the neutral
// tri-state (#646). Only the two unambiguous conflict statuses map to
// Conflict; everything else (mergeable, ci_*, checking, draft_status, …) is
// either clean or transient and maps to OK. An empty status (older GitLab that
// doesn't return the field) maps to Unknown.
//
// Conservative bias: we only raise Conflict on the statuses GitLab documents
// as a real merge obstruction, so the conflict gauge/alert never false-fires
// on a "still computing" status.
func mergeableFromGitLab(detailed string) platform.MergeableState {
	switch detailed {
	case "":
		return platform.MergeableUnknown
	case "conflict", "broken_status":
		return platform.MergeableConflict
	default:
		// mergeable, checking, ci_still_running, ci_must_pass,
		// discussions_not_resolved, draft_status, not_approved, etc. —
		// none of these is a base-branch merge conflict.
		return platform.MergeableOK
	}
}

// doRequest performs an authenticated GitLab API request through the shared
// forge transport (circuit breaker + no-leak error contract, see
// platform.ForgeTransport). A 403 matches errors.Is(err, platform.ErrForbidden)
// so handlers can map a missing-api-scope token to a clean 403. Response
// headers are unused: GitLab pagination counts entries, not Link headers.
func (c *Client) doRequest(method, path string, body any) ([]byte, error) {
	b, _, err := c.transport.Do(method, path, body)
	return b, err
}
