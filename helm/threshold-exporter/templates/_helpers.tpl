{{- /*
  The config-validation CronJob's memory (#3353 owner ruling): NOT a second
  number to keep in step with the tree, but the exporter's own
  `resources.limits.memory` × `configValidation.memoryFactor`. The operator
  who raises the exporter for more tenants raises this with it. Measured on
  generated trees (synthetic-v2): validate-config peaked at 2.5× the
  exporter's load RSS at 500 tenants and 3.2× at 5000; the default factor
  is 4. Too small still fails LOUD: the Job is OOM-killed, fails, and
  CronJobLastRunFailed fires.
  The quantity must be an integer with a Kubernetes binary or decimal suffix
  (Ki…Ti, k/M/G/T — the decimal kilo is a lowercase k) or plain bytes;
  anything else fails the render rather than guessing.
*/ -}}
{{- define "threshold-exporter.validationMemory" -}}
{{- $limits := (.Values.resources | default dict).limits | default dict -}}
{{- $q := toString ($limits.memory | default "") -}}
{{- if not $q -}}
{{- fail "configValidation.enabled needs resources.limits.memory: the CronJob's memory is the exporter's limit × configValidation.memoryFactor (#3353)" -}}
{{- end -}}
{{- if not (regexMatch "^[0-9]+(Ki|Mi|Gi|Ti|k|M|G|T)?$" $q) -}}
{{- fail (printf "resources.limits.memory %q: configValidation derives its memory from it and reads only an integer with an optional Ki/Mi/Gi/Ti/k/M/G/T suffix (#3353)" $q) -}}
{{- end -}}
{{- /* memoryFactor: a positive integer — values.schema.json's to enforce. */ -}}
{{- $n := regexFind "^[0-9]+" $q | atoi -}}
{{- $unit := regexReplaceAll "^[0-9]+" $q "" -}}
{{- printf "%d%s" (mul $n (int64 .Values.configValidation.memoryFactor)) $unit -}}
{{- end -}}

{{- /*
  GOMEMLIMIT for the exporter: exporter.goMemLimit as given, else 75% of
  resources.limits.memory, so whoever raises the limit raises this with it. A
  fixed default would hold a large tree back: 5000 tenants under 1Gi took
  twice as long to scrape with 192MiB as with 768MiB. Empty (no env var) when
  extraEnv already sets GOMEMLIMIT (a second entry of the same name breaks
  server-side apply), or when the limit is missing or not an integer with a
  Kubernetes suffix: unlike validationMemory above, an unset GOMEMLIMIT is
  only a missing safety margin, not a reason to refuse the install.
*/ -}}
{{- define "threshold-exporter.goMemLimit" -}}
{{- $given := false -}}
{{- range .Values.extraEnv }}{{- if eq (toString .name) "GOMEMLIMIT" }}{{- $given = true -}}{{- end }}{{- end -}}
{{- $q := toString (((.Values.resources | default dict).limits | default dict).memory | default "") -}}
{{- if $given -}}
{{- else if .Values.exporter.goMemLimit -}}
{{- .Values.exporter.goMemLimit -}}
{{- else if regexMatch "^[0-9]+(Ki|Mi|Gi|Ti|k|M|G|T)?$" $q -}}
{{- $unit := dict "" 1 "Ki" 1024 "Mi" 1048576 "Gi" 1073741824 "Ti" 1099511627776 "k" 1000 "M" 1000000 "G" 1000000000 "T" 1000000000000 -}}
{{- $bytes := mul (regexFind "^[0-9]+" $q | int64) (get $unit (regexReplaceAll "^[0-9]+" $q "") | int64) -}}
{{- printf "%dMiB" (max 1 (div (mul $bytes 3) 4194304)) -}}
{{- end -}}
{{- end -}}

{{- /*
  ADR-207: the assembler's ConfigMap list (`thresholdConfig.configMaps`,
  written by `da-guard confd-split` as values.yaml), the only source of the
  conf.d tree: this chart renders no ConfigMap. Returned as a JSON array so
  every reader takes the list from ONE guard. Refused: an empty list (the
  chart has nothing to mount), a non-list, an entry that is not a non-empty
  string, and a name listed twice (one source twice in a projected volume).
*/ -}}
{{- define "threshold-exporter.configMaps" -}}
{{- $list := .Values.thresholdConfig.configMaps -}}
{{- if kindIs "invalid" $list -}}{{- $list = list -}}{{- end -}}
{{- if not (kindIs "slice" $list) -}}
{{- fail (printf "thresholdConfig.configMaps must be a LIST of ConfigMap names (the values.yaml `da-guard confd-split` writes), got %s" (kindOf $list)) -}}
{{- end -}}
{{- if not $list -}}
{{- fail "thresholdConfig.configMaps is empty: this chart renders no ConfigMap of its own. Assemble conf.d with `da-guard confd-split --config-dir <conf.d> --out-dir DIR`, apply DIR/configmaps.yaml (server-side) and install with -f DIR/values.yaml; moving from thresholdConfig.tenants/defaults or existingConfigMap: docs/integration/gitops-deployment.en.md, section 'Moving from an older chart to shards'" -}}
{{- end -}}
{{- range $list -}}
{{- if not (and (kindIs "string" .) .) -}}
{{- fail (printf "thresholdConfig.configMaps: every entry must be a non-empty ConfigMap name (string), got %s %v" (kindOf .) .) -}}
{{- end -}}
{{- end -}}
{{- if ne (len $list) (len (uniq $list)) -}}
{{- fail "thresholdConfig.configMaps lists a ConfigMap twice: re-run the assembler instead of editing its values.yaml" -}}
{{- end -}}
{{- toJson $list -}}
{{- end -}}

{{- /*
  The `config` volume's source, for every reader of the conf.d tree (the
  exporter's Deployment and the config-validation CronJob): one projected
  volume over the assembler's list, each source required (no `optional`: a
  missing ConfigMap keeps the pod from starting instead of starting it with
  part of the tree).
*/ -}}
{{- define "threshold-exporter.configSource" -}}
projected:
  sources:
  {{- range include "threshold-exporter.configMaps" . | fromJsonArray }}
  - configMap:
      name: {{ . | quote }}
  {{- end }}
{{- end -}}

{{- /*
  The decode emptyDir's sizeLimit (-config-decode-dir). The decoder writes
  one file at a time beside the copy it replaces, so the copy holds the
  mount plus one file. The kubelet measures an emptyDir in filesystem
  blocks, so a small file takes a whole block: the cost follows the number
  of files as much as their bytes. One Mi per ConfigMap plus one, which
  holds while the assembler's key boundaries keep a ConfigMap near 64 files
  (a 512 KiB ConfigMap of a few hundred files can outgrow it), and never
  under 16Mi, so a small tree whose files all land in one or two ConfigMaps
  is not evicted.
*/ -}}
{{- define "threshold-exporter.decodeSizeLimit" -}}
{{- $list := include "threshold-exporter.configMaps" . | fromJsonArray -}}
{{- printf "%dMi" (max (add (len $list) 1) 16) -}}
{{- end -}}

{{- /*
  ADR-207 §Decision item 7: "true" when the shard-owner init container, its
  ServiceAccount and Role render.
*/ -}}
{{- define "threshold-exporter.shardOwner" -}}
{{- if (.Values.shardOwner | default dict).enabled -}}true{{- end -}}
{{- end -}}

{{/*
"@sha256:…" for a first-party image, or nothing. A published chart carries the
digest of every image released with it as Chart.yaml annotations
(release_publish.py pin-charts, ADR-505), so it runs the bytes the release
scanned even if a tag moves. Used only for the image exactly as published:
another tag, or a mirror (which may repack the image), runs by tag.
Arguments: root, image (release name), repository, tag.
*/}}
{{- define "threshold-exporter.releaseDigest" -}}
{{- $digest := index (.root.Chart.Annotations | default dict) (printf "release.dynamic-alerting.io/%s" .image) -}}
{{- if and $digest (eq .repository (printf "ghcr.io/vencil/%s" .image)) (eq .tag (printf "v%s" .root.Chart.AppVersion)) -}}
@{{ $digest }}
{{- end -}}
{{- end }}
