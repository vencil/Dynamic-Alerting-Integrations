{{/*
Expand the name of the chart.
*/}}
{{- define "da-portal.name" -}}
{{- .Chart.Name | trunc 63 | trimSuffix "-" }}
{{- end }}

{{/*
Common labels
*/}}
{{- define "da-portal.labels" -}}
helm.sh/chart: {{ .Chart.Name }}-{{ .Chart.Version }}
app.kubernetes.io/name: {{ include "da-portal.name" . }}
app.kubernetes.io/instance: {{ .Release.Name }}
app.kubernetes.io/version: {{ .Chart.AppVersion | quote }}
app.kubernetes.io/managed-by: {{ .Release.Service }}
app.kubernetes.io/part-of: dynamic-alerting
{{- end }}

{{/*
Selector labels
*/}}
{{- define "da-portal.selectorLabels" -}}
app.kubernetes.io/name: {{ include "da-portal.name" . }}
app.kubernetes.io/instance: {{ .Release.Name }}
{{- end }}

{{/*
"@sha256:…" for a first-party image, or nothing. A published chart carries the
digest of every image released with it as Chart.yaml annotations
(release_publish.py pin-charts, ADR-505), so it runs the bytes the release
scanned even if a tag moves. Used only for the image exactly as published:
another tag, or a mirror (which may repack the image), runs by tag.
Arguments: root, image (release name), repository, tag.
*/}}
{{- define "da-portal.releaseDigest" -}}
{{- $digest := index (.root.Chart.Annotations | default dict) (printf "release.dynamic-alerting.io/%s" .image) -}}
{{- if and $digest (eq .repository (printf "ghcr.io/vencil/%s" .image)) (eq .tag (printf "v%s" .root.Chart.AppVersion)) -}}
@{{ $digest }}
{{- end -}}
{{- end }}
