/**
 * The words of the routing form: a label per field, why a field is not
 * filled in, and what a refusal of the route generator means to whoever
 * filled the form. A finding with no entry here is shown with the
 * generator's own message alone.
 */
const t = window.__t || ((zh, en) => en);

const LABELS = {
  receiver: ['接收端', 'Receiver'],
  group_by: ['合併成一則通知的 label', 'Group by labels'],
  group_wait: ['第一則通知前先等', 'Wait before the first notification'],
  group_interval: ['同一組有新告警時，隔多久再通知', 'Interval for new alerts in a group'],
  repeat_interval: ['還沒解決時，隔多久再提醒', 'Reminder interval while unresolved'],
  overrides: ['依告警分流', 'By alert'],
  routes: ['依 label 分流', 'By label'],
  url: ['網址', 'URL'],
  send_resolved: ['解除時也通知', 'Also notify when resolved'],
  http_config: ['HTTP 連線設定', 'HTTP client settings'],
  to: ['收件人', 'Recipients'],
  smarthost: ['SMTP 伺服器', 'SMTP server'],
  from: ['寄件人', 'From'],
  auth_username: ['SMTP 帳號', 'SMTP username'],
  auth_password: ['SMTP 密碼', 'SMTP password'],
  require_tls: ['一定要用 TLS', 'Require TLS'],
  html: ['HTML 內文範本', 'HTML body template'],
  text: ['內文範本', 'Body template'],
  headers: ['郵件標頭', 'Email headers'],
  api_url: ['Slack webhook 網址', 'Slack webhook URL'],
  channel: ['頻道', 'Channel'],
  title: ['標題範本', 'Title template'],
  title_link: ['標題連結', 'Title link'],
  icon_emoji: ['圖示 emoji', 'Icon emoji'],
  webhook_url: ['Teams webhook 網址', 'Teams webhook URL'],
  username: ['顯示名稱', 'Username'],
  icon_url: ['圖示網址', 'Icon URL'],
  service_key: ['Service key（v1）', 'Service key (v1)'],
  routing_key: ['Routing key（v2）', 'Routing key (v2)'],
  severity: ['嚴重度', 'Severity'],
  description: ['說明範本', 'Description template'],
  client: ['來源名稱', 'Client name'],
  client_url: ['來源網址', 'Client URL'],
  alertname: ['告警名稱', 'Alert name'],
  metric_group: ['指標群組', 'Metric group'],
  match: ['label 符合', 'Labels equal'],
};
const labelOf = (name) => (LABELS[name] ? t(...LABELS[name]) : name);

const PROBLEMS = {
  required: ['必填。', 'Required.'],
  exactly_one: ['兩者填一個，也只能填一個。', 'Fill in exactly one of the two.'],
  duration: ['時間寫法不對，例如 30s、5m、1h30m。', 'Not a duration. Examples: 30s, 5m, 1h30m.'],
  format: ['格式不對。', 'Not in the expected format.'],
  label: ['名稱不能空白，也只能用這個欄位允許的字元。', 'A name is needed, in the characters this field allows.'],
  duplicate: ['名稱重複了。', 'This name is already used.'],
  secret_key: ['Secret 的 key 只能用英數字與 - _ .', 'A Secret key takes letters, digits and - _ . only.'],
  secret_shared: ['別名只能用小寫英數字與 -', 'An alias takes lowercase letters, digits and - only.'],
};
const problemText = (reason) => t(...PROBLEMS[reason]);

// Keys are the generator's finding kinds; tests/routing-form-data.test.ts
// holds each to its table (scripts/tools/ops/_grar_merge.py FINDING_KINDS).
const REFUSALS = {
  receiver_domain_not_allowed: ['平台不允許送到這個網域。請改用允許的網域，或請平台管理者加入允許清單。',
    'The platform does not allow this domain. Use an allowed one, or ask the platform operator to allow it.'],
  receiver_host_unparseable: ['看不出網址的主機名稱，請檢查網址。', 'The host of the URL cannot be read. Check the URL.'],
  domain_policy_violation: ['違反這個租戶所屬業務域的規定（例如不能用的接收端類型，或提醒間隔過長）。',
    'This breaks the policy of the tenant\'s domain (for example a receiver type it forbids, or a reminder interval that is too long).'],
  unknown_routing_profile: ['找不到這個路由設定檔。請選清單裡的，或清除它。', 'There is no such routing profile. Choose one from the list, or clear it.'],
  credential_plaintext: ['不能直接寫憑證，請改成引用 Secret。', 'A credential cannot be written out. Reference a Secret instead.'],
  missing_receiver_field: ['接收端缺少必要的欄位。', 'The receiver lacks a field it needs.'],
  invalid_receiver_field: ['接收端有欄位的值不能用。', 'A field of the receiver has a value that cannot be used.'],
  unknown_receiver_type: ['不支援這種接收端。', 'This receiver type is not supported.'],
  timing_value_replaced: ['時間的寫法 Alertmanager 讀不懂。', 'Alertmanager cannot read this duration.'],
  unknown_override_metric_group: ['沒有告警屬於這個指標群組，這條分流不會有作用。', 'No alert belongs to this metric group, so the entry does nothing.'],
  conflicting_override_matcher: ['告警名稱和指標群組只能填一個。', 'Fill in the alert name or the metric group, not both.'],
  empty_override_matcher: ['告警名稱和指標群組要填一個。', 'Fill in the alert name or the metric group.'],
  routing_group_by_invalid: ['合併用的 label 不能空白或重複。', 'Group-by labels cannot be empty or repeated.'],
  secret_ref_destination_unconfined: ['這個 Secret 會送到你填的目的地，所以目的地要在平台的允許清單裡。',
    'This Secret is sent to the destination you fill in, so that destination has to be on the platform\'s allow list.'],
  secret_ref_shared_confined: ['這個欄位只能引用租戶自己的 Secret，不能用共用的。', 'This field takes only the tenant\'s own Secret, not a shared one.'],
  secret_ref_shared_field_not_allowed: ['平台沒有開放這個共用 Secret 用在這個欄位。', 'The platform does not allow this shared Secret in this field.'],
  secret_ref_shared_unknown: ['平台沒有這個共用 Secret 別名。', 'The platform lists no shared Secret by this alias.'],
};
const refusalText = (kind) => (REFUSALS[kind] ? t(...REFUSALS[kind]) : '');

export { LABELS, REFUSALS, labelOf, problemText, refusalText };
