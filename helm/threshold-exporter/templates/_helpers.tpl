{{- /*
  The ConfigMap the exporter reads its conf.d from (#1425): the operator's
  `thresholdConfig.existingConfigMap`, else the chart's own
  `threshold-config`. ONE definition for every reader of that tree — the
  exporter's Deployment and the config-validation CronJob (#3353), which
  must judge exactly what the exporter reads. A non-string value
  (`--set thresholdConfig.existingConfigMap=true`) would mount a ConfigMap
  literally named "true"; it is refused instead.
*/ -}}
{{- define "threshold-exporter.configMapName" -}}
{{- if include "threshold-exporter.configMaps" . | fromJsonArray -}}
{{- fail "threshold-exporter.configMapName is the single-ConfigMap path; thresholdConfig.configMaps is set (a chart bug: use threshold-exporter.configSource)" -}}
{{- end -}}
{{- $existing := .Values.thresholdConfig.existingConfigMap -}}
{{- if not (or (kindIs "invalid" $existing) (kindIs "string" $existing)) -}}
{{- fail (printf "thresholdConfig.existingConfigMap must be a ConfigMap NAME (string), got %s" (kindOf $existing)) -}}
{{- end -}}
{{- $existing | default "threshold-config" -}}
{{- end -}}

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
  ADR-042: the assembler's ConfigMap list (`thresholdConfig.configMaps`,
  written by `da-guard confd-split` as values.yaml). Returned as
  a JSON array so every reader takes the list from ONE guard. Refused: a
  non-list, an entry that is not a non-empty string, a name listed twice
  (one source twice in a projected volume), and the list together with
  `existingConfigMap` (two answers to "which ConfigMaps"). Empty: the
  single-ConfigMap path below, unchanged.
*/ -}}
{{- define "threshold-exporter.configMaps" -}}
{{- $list := .Values.thresholdConfig.configMaps -}}
{{- if kindIs "invalid" $list -}}{{- $list = list -}}{{- end -}}
{{- if not (kindIs "slice" $list) -}}
{{- fail (printf "thresholdConfig.configMaps must be a LIST of ConfigMap names (the values.yaml `da-guard confd-split` writes), got %s" (kindOf $list)) -}}
{{- end -}}
{{- range $list -}}
{{- if not (and (kindIs "string" .) .) -}}
{{- fail (printf "thresholdConfig.configMaps: every entry must be a non-empty ConfigMap name (string), got %s %v" (kindOf .) .) -}}
{{- end -}}
{{- end -}}
{{- if ne (len $list) (len (uniq $list)) -}}
{{- fail "thresholdConfig.configMaps lists a ConfigMap twice: re-run the assembler instead of editing its values.yaml" -}}
{{- end -}}
{{- if and $list .Values.thresholdConfig.existingConfigMap -}}
{{- fail "thresholdConfig.configMaps and thresholdConfig.existingConfigMap are both set: the assembler's list replaces existingConfigMap; set one" -}}
{{- end -}}
{{- toJson $list -}}
{{- end -}}

{{- /*
  The `config` volume's source, for every reader of the conf.d tree (the
  exporter's Deployment and the config-validation CronJob): one projected
  volume over the assembler's list, each source required (no `optional`: a
  missing ConfigMap keeps the pod from starting instead of starting it with
  part of the tree), else the single ConfigMap of threshold-exporter.configMapName.
*/ -}}
{{- define "threshold-exporter.configSource" -}}
{{- $list := include "threshold-exporter.configMaps" . | fromJsonArray -}}
{{- if $list -}}
projected:
  sources:
  {{- range $list }}
  - configMap:
      name: {{ . | quote }}
  {{- end }}
{{- else -}}
configMap:
  name: {{ include "threshold-exporter.configMapName" . | quote }}
{{- end -}}
{{- end -}}

{{- /*
  The decode emptyDir's sizeLimit (-config-decode-dir). The decoder writes
  one file at a time beside the copy it replaces, so the copy holds the
  mount plus one file. The kubelet measures an emptyDir in filesystem
  blocks, so a small file takes a whole block: the cost follows the number
  of files as much as their bytes. With the assembler's list: one Mi per
  ConfigMap plus one, which holds while the assembler's key boundaries keep
  a ConfigMap near 64 files (a 512 KiB ConfigMap of a few hundred files can
  outgrow it), and never under the fixed 16Mi, so a small tree whose files
  all land in one or two ConfigMaps is not evicted. Without the list: one
  ConfigMap of at most 1 MiB, the fixed 16Mi.
*/ -}}
{{- define "threshold-exporter.decodeSizeLimit" -}}
{{- $list := include "threshold-exporter.configMaps" . | fromJsonArray -}}
{{- if $list -}}
{{- printf "%dMi" (max (add (len $list) 1) 16) -}}
{{- else -}}
16Mi
{{- end -}}
{{- end -}}

{{- /*
  ADR-042 point 7: "true" when the shard-owner init container, its
  ServiceAccount and Role render — shardOwner.enabled and a shard list (the
  single ConfigMap is not collected: its name never changes).
*/ -}}
{{- define "threshold-exporter.shardOwner" -}}
{{- if and (.Values.shardOwner | default dict).enabled (include "threshold-exporter.configMaps" . | fromJsonArray) -}}true{{- end -}}
{{- end -}}
