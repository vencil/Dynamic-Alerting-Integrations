{{/*
The packs this release installs, as a JSON list: every pack in files/ less
disabledPacks. A name that is no pack, or a pack that must be loaded, fails.
*/}}
{{- define "rule-packs.packs" -}}
{{- $required := (.Files.Get "files/chart-data.yaml" | fromYaml).requiredPacks }}
{{- $all := list }}
{{- range $path, $_ := .Files.Glob "files/configmap-rules-*.yaml" }}
{{- $all = append $all (base $path | trimPrefix "configmap-rules-" | trimSuffix ".yaml") }}
{{- end }}
{{- range .Values.disabledPacks }}
{{- if not (has . $all) }}
{{- fail (printf "disabledPacks: no pack is named %q (packs: %s)" . (join ", " $all)) }}
{{- end }}
{{- if has . $required }}
{{- fail (printf "disabledPacks: %q cannot be left out; without it silent mode and missing-exporter alerts stop working without an error" .) }}
{{- end }}
{{- end }}
{{- $packs := list }}
{{- range $all }}
{{- if not (has . $.Values.disabledPacks) }}
{{- $packs = append $packs . }}
{{- end }}
{{- end }}
{{- toJson $packs }}
{{- end }}

{{/* Labels: .own the chart's, which win over .extra, the installer's. */}}
{{- define "rule-packs.labels" -}}
{{- $own := merge .own (dict
      "app.kubernetes.io/part-of" "dynamic-alerting"
      "app.kubernetes.io/managed-by" .root.Release.Service
      "helm.sh/chart" (printf "%s-%s" .root.Chart.Name .root.Chart.Version | replace "+" "_")) }}
{{- mergeOverwrite (dict) .extra $own | toYaml }}
{{- end }}
