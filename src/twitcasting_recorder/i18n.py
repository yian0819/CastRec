"""User-facing strings in Simplified Chinese, Japanese and English."""
from __future__ import annotations

LANGUAGES = {"zh-CN": "简体中文", "ja-JP": "日本語", "en-US": "English"}

_ROWS = """
err_media_cancelled|已取消视频处理|動画処理をキャンセルしました|Media processing cancelled by request
err_media_timeout|视频处理超时|動画処理がタイムアウトしました|Media processing timed out
err_shutdown|正在等待安全退出|安全な終了を待っています|Waiting for safe shutdown
processing_result|封装结果|再多重化の結果|Remux result
source_name|实际直播源|選択された配信ソース|Selected source
cleanup_RETAINED|已保留原始分段|元のセグメントを保持|Source retained
cleanup_DELETE_PENDING|清理待确认|削除確認待ち|Cleanup pending
cleanup_DELETED|已清理原始分段|元のセグメントを削除済み|Source removed
cleanup_UNKNOWN|保留状态未知|保存状態不明|Retention unknown
tray_running|CastRec 仍在后台运行。双击托盘图标可恢复窗口。|CastRec はバックグラウンドで動作中です。トレイアイコンをダブルクリックして開きます。|CastRec is still running. Double-click the tray icon to reopen it.
instance_busy|无法连接正在运行的实例。请检查系统托盘，或等待退出后重试。|起動中のアプリに接続できません。トレイを確認するか、終了後に再試行してください。|Cannot contact the running instance. Check the tray or retry after it exits.
startup_failure|启动失败。请检查设置、数据文件夹权限及数据库，然后重试。|起動できません。設定、データフォルダーの権限、データベースを確認してください。|Startup failed. Check settings, data folder permissions and the database before retrying.
path_cloud_warning|云同步可能影响录制性能或造成同步冲突。建议录制后再同步。|クラウド同期は録画性能に影響したり、競合を起こす場合があります。録画後の同期を推奨します。|Cloud sync may affect recording performance or cause conflicts. Consider syncing after recording.
path_invalid|请选择有效的文件夹路径。|有効なフォルダーを選択してください。|Choose a valid folder path.
path_runtime|请选择应用程序目录以外的文件夹。|アプリの実行フォルダー以外を選択してください。|Choose a folder outside the application runtime.
path_system|请选择系统保护目录以外的文件夹。|システム保護フォルダー以外を選択してください。|Choose a folder outside protected system directories.
path_overlap|录制目录不能与应用数据或配置目录重叠。请选择独立文件夹。|録画先とアプリのデータ・設定フォルダーが重複しています。別のフォルダーを選択してください。|Choose a recording folder separate from application data and settings.
path_unavailable|驱动器不可用。请检查连接并重新选择文件夹。|ドライブを利用できません。接続を確認してフォルダーを選び直してください。|The drive is unavailable. Check its connection and choose the folder again.
path_access|无法写入此文件夹。请检查权限或选择其他位置。|このフォルダーに書き込めません。権限を確認するか別の場所を選択してください。|This folder is not writable. Check permissions or choose another location.
path_space|此位置的可用空间低于安全阈值。请选择空间更大的位置或调整磁盘策略。|空き容量が安全しきい値を下回っています。別の場所を選ぶかディスク設定を変更してください。|Free space is below the safety threshold. Choose another location or adjust the disk policy.
theme|主题|テーマ|Theme
theme_system|跟随系统|システムに合わせる|System
theme_light|浅色|ライト|Light
theme_dark|深色|ダーク|Dark
rate_remaining|剩余 API 请求额度：{n}|API リクエスト残数：{n}|API requests remaining: {n}
available|可用|利用可能|Available
unavailable|不可用|利用不可|Unavailable
worker_count|活动会话：{n}|実行中のセッション：{n}|Active sessions: {n}
uptime|运行时间：{value}|起動時間：{value}|Uptime: {value}
streamers|主播|配信者|Streamers
diagnostics|诊断中心|診断センター|Diagnostics
diagnostic_refresh|刷新诊断|診断を更新|Refresh diagnostics
diagnostic_preview|预览诊断报告|診断レポートを確認|Review diagnostic report
diagnostic_export|导出诊断报告|診断レポートを保存|Export diagnostic report
diagnostic_description|报告仅包含环境、设置摘要和日志级别及代码，不包含账号、路径或凭据。|環境、設定の概要、ログの重要度とコードのみを含みます。アカウント、パス、認証情報は含みません。|Includes environment, settings summaries, log severity and codes. Accounts, paths and credentials are excluded.
severity|日志级别|重要度|Severity
search|搜索|検索|Search
all_levels|全部级别|すべて|All levels
open_logs|打开日志目录|ログフォルダーを開く|Open log folder
action_retry|稍后重试|後で再試行してください|Try again later
action_review|检查诊断信息|診断情報を確認してください|Review diagnostics
err_auth|认证失败|認証エラー|Authentication failed
err_api|API 请求失败|API リクエストに失敗しました|API request failed
err_network|网络连接失败|ネットワーク接続に失敗しました|Network connection failed
err_record_start|录制启动失败|録画を開始できませんでした|Recording could not start
err_record_runtime|录制失败|録画に失敗しました|Recording failed
err_media_input|不支持的媒体格式|未対応のメディア形式|Unsupported media input
err_worker|录制进程失败|録画プロセスのエラー|Recording worker failed
err_record_stop|停止录制失败|録画を停止できませんでした|Recording could not stop
err_database|数据库错误|データベースエラー|Database error
err_filesystem|文件访问失败|ファイルにアクセスできません|File access failed
err_disk|磁盘空间不足|ディスクの空き容量不足|Insufficient disk space
err_media_tool|媒体工具失败|メディアツールのエラー|Media tool failed
err_media_validation|媒体验证失败|メディア検証に失敗しました|Media validation failed
err_config|配置错误|設定エラー|Configuration error
err_gui|界面操作失败|画面操作に失敗しました|Interface operation failed
err_internal|内部错误|内部エラー|Internal error
keep_segments|保留原始录制分段|元の録画セグメントを保持する|Keep original recording segments
last_duration|上次录制时长：{n}|前回の録画時間：{n}|Previous recording duration: {n}
current_duration|当前录制时长：{n}|現在の録画時間：{n}|Current recording duration: {n}
copy_error|复制错误信息|エラーをコピー|Copy error details
record_start_failed|录制启动失败|録画を開始できませんでした|Recording failed to start
record_failed|录制过程中失败|録画中にエラーが発生しました|Recording failed
database_failed|数据库持久化失败|データベースの保存に失敗しました|Database persistence failed
media_failed|视频处理失败|動画処理に失敗しました|Video processing failed
live_check_failed|直播检测失败|配信確認に失敗しました|Live check failed
HLS_HIGH|HLS 高画质|HLS 高画質|HLS High
HLS_MEDIUM|HLS 中画质|HLS 中画質|HLS Medium
HLS_LOW|HLS 低画质|HLS 低画質|HLS Low
WS_MAIN|WebSocket 主源|WebSocket メイン|WebSocket Main
WS_MOBILESOURCE|WebSocket 移动源|WebSocket モバイル|WebSocket Mobile
WS_BASE|WebSocket 基础源|WebSocket ベース|WebSocket Base
CONNECTING|正在连接直播源|配信元に接続中|Connecting to stream
START_FAILED|录制启动失败|録画開始に失敗|Recording failed to start
WAITING_RETRY|等待重试|再試行待ち|Waiting to retry
SOURCE_ERROR|直播源错误|配信元のエラー|Stream source error
quality_best|最高画质|最高画質|Best quality
quality_worst|最低画质|最低画質|Lowest quality
quality_inherit|跟随全局设置|全体設定に従う|Use global setting
quality_legacy|保留现有设置（{value}）|現在の設定を保持（{value}）|Keep current setting ({value})
quality_next|下次录制时生效。|次の録画から適用されます。|Applies to the next recording.
actual_quality|实际录制画质：{value}|実際の録画画質：{value}|Actual recording quality: {value}
not_monitored|未监控|監視していません|Not monitored
checking|正在检测|確認中|Checking
detection_failed|检测失败|確認に失敗|Detection failed
check_now|立即检测|今すぐ確認|Check now
last_check|最后检测：{value}|最終確認：{value}|Last checked: {value}
last_success|最后成功检测：{value}|最終成功確認：{value}|Last successful check: {value}
last_result|最近结果：{value}|直近の結果：{value}|Last result: {value}
last_confirmed|上次确认：{status}（{time}）|前回の確認：{status}（{time}）|Last confirmed: {status} ({time})
check_failure|检测失败原因：{value}|確認失敗の理由：{value}|Check failed: {value}
check_timeout|请求超时|リクエストがタイムアウトしました|Request timed out
check_network|网络连接失败|ネットワーク接続に失敗しました|Network connection failed
check_failed|无法确认直播状态|配信状態を確認できません|Could not confirm live status
folder_failed|无法打开路径，请检查路径和权限。|パスを開けません。パスと権限を確認してください。|Could not open the path. Check the path and permissions.
startup|登录 Windows 后启动|Windows ログイン時に起動|Start at Windows sign-in
start_hidden|启动后隐藏到托盘|起動時にトレイに格納|Start hidden in tray
auto_monitor|启动后自动监控|起動後に自動監視|Start monitoring automatically
notifications|显示 Windows 通知|Windows 通知を表示|Show Windows notifications
tray_close|关闭窗口时隐藏到托盘|閉じるとトレイに格納|Hide to tray when closing
minimize_tray|最小化到托盘|最小化時にトレイに格納|Minimize to tray
not_connected|尚未连接账号，监控需要先完成认证。|監視にはアカウントの認証が必要です。|Connect an account before monitoring.
file_size|大小 {n} MiB|サイズ {n} MiB|Size {n} MiB
media_duration|时长 {n}|時間 {n}|Duration {n}
open_file|打开文件|ファイルを開く|Open file
open_window|打开主窗口|ウィンドウを開く|Open window
safe_exit|安全退出|安全に終了|Exit safely
first_run|首次使用设置|初期設定|First-time setup
first_intro|选择语言和录制目录，连接账号后添加主播并开始监控。|言語と保存先を選び、認証後に配信者を追加します。|Choose a language and recording folder, then connect and add a streamer.
continue|继续|続行|Continue
public_auth_note|使用官方浏览器授权，每位用户独立授权。|公式ブラウザー認証で各ユーザーが個別に許可します。|Authorize in your browser with your own account.
public_auth_missing|发行者尚未配置公开应用 ID。可使用高级认证或稍后连接。|公開アプリ ID が未設定です。詳細認証を使用するか後で接続してください。|The publisher has not configured the public app ID. Use advanced authentication or connect later.
overview|全部主播|配信者一覧|All streamers
history|录制历史|録画履歴|Recording history
logs|运行日志|ログ|Logs
settings|设置|設定|Settings
add|添加|追加|Add
input|输入主播 URL 或 ID|配信者の URL または ID|Streamer URL or ID
monitor_start|开始监控|監視開始|Start monitoring
monitor_stop|停止监控|監視停止|Stop monitoring
monitor_on|监控中|監視中|Monitoring
monitor_off|监控已停止|監視停止中|Monitoring stopped
recording_count|正在录制 {n} 个|録画中 {n} 件|{n} recording
streamers_count|共 {n} 位主播|配信者 {n} 人|{n} streamers
empty|还没有主播，请在左侧输入 URL 或 ID 添加。|配信者がありません。左側から追加してください。|Add a streamer using a URL or ID on the left.
detail|主播详情|配信者の詳細|Streamer details
open_page|打开主播主页|配信者ページを開く|Open streamer page
open_folder|打开录制目录|録画フォルダーを開く|Open recording folder
auto|自动录制|自動録画|Automatic recording
auto_short|自动|自動|Auto
record_start|手动开始录制|手動録画開始|Start recording
record_stop|停止录制|録画停止|Stop recording
record_hint|仅在监控中且已确认直播时可以开始录制。|監視中で配信が確認された場合のみ録画できます。|Recording requires active monitoring and a confirmed live broadcast.
remove|移除主播|配信者を削除|Remove streamer
confirm_remove|移除此主播？录制文件和历史记录将保留。|配信者を削除しますか？録画と履歴は残ります。|Remove this streamer? Recordings and history will be kept.
refresh|刷新资料|プロフィールを更新|Refresh profile
recent|最近录制|最近の録画|Recent recordings
quality|录制质量偏好|録画品質の優先順|Quality preference
quality_hint|用逗号分隔，例如 best,720p|カンマ区切り（例 best,720p）|Comma-separated, e.g. best,720p
save|保存|保存|Save
cancel|取消|キャンセル|Cancel
close|关闭|閉じる|Close
edit|编辑|編集|Edit
general|常规|一般|General
language|界面语言|表示言語|Language
data_dir|应用数据目录|アプリデータフォルダー|Application data directory
recordings_dir|录制保存目录|録画保存フォルダー|Recording directory
auth|账号与认证|アカウント認証|Account & authentication
auth_none|未连接认证|未認証|Not authenticated
auth_token|用户令牌已载入|ユーザートークンを使用中|User token loaded
auth_app|应用认证已载入|アプリ認証を使用中|Application credentials loaded
connect|连接账号|アカウントを連携|Connect account
clear|清除认证|認証を消去|Clear authentication
manual_token|手动导入 Token|トークンを手動入力|Import token
advanced_auth|应用认证（高级）|アプリ認証（詳細）|Application credentials (advanced)
client_id|Client ID|Client ID|Client ID
client_secret|Client Secret|Client Secret|Client Secret
token|访问令牌|アクセストークン|Access token
persist|使用 Windows 安全存储|Windows の安全な保存を使用|Use Windows protected storage
expiry|有效期至 {date}|有効期限 {date}|Expires {date}
expired|认证已过期，请重新连接。|認証の期限が切れました。再連携してください。|Authentication expired; reconnect.
expiring|认证即将过期，请提前更新。|認証の期限が近づいています。更新してください。|Authentication expires soon; reconnect.
denied|授权被拒绝或已超时。|認証が拒否されたか、時間切れです。|Authorization was denied or timed out.
oauth_note|请使用自己注册的应用，并将回调地址设为 http://127.0.0.1:8765/callback。授权在系统浏览器中完成。|登録済みの自分のアプリを使用し、コールバックを http://127.0.0.1:8765/callback に設定してください。|Use your own registered application with callback http://127.0.0.1:8765/callback. Authorization opens in your browser.
auth_note|认证仅用于公开资料与直播状态，不会解锁受限直播。|認証は公開情報と配信状態に使用します。限定配信の制限は解除されません。|Authentication does not unlock restricted broadcasts.
record_settings|录制设置|録画設定|Recording settings
container|输出格式|出力形式|Output format
poll|轮询间隔（秒）|確認間隔（秒）|Polling interval (seconds)
advanced|高级设置|詳細設定|Advanced settings
retries|最大重连次数|最大再試行回数|Maximum reconnect attempts
delay|重连等待（秒）|再試行待機（秒）|Reconnect delay (seconds)
space|磁盘保留空间（GiB）|空き容量の下限（GiB）|Minimum free space (GiB)
disk_action|磁盘不足处理|容量不足時の動作|Low disk action
stop_safely|安全停止|安全に停止|Stop safely
warn_only|仅警告|警告のみ|Warn only
tools|FFmpeg / FFprobe 目录|FFmpeg / FFprobe フォルダー|FFmpeg / FFprobe directory
tolerance|时长容差（秒）|時間の許容差（秒）|Duration tolerance (seconds)
browse|浏览…|参照…|Browse…
settings_stop|请先停止监控再更改录制设置。语言可随时切换。|録画設定の変更前に監視を停止してください。言語はいつでも変更できます。|Stop monitoring to change recording settings. Language can be changed anytime.
searching|正在查询主播资料…|プロフィールを取得中…|Looking up streamer…
added|主播已添加|配信者を追加しました|Streamer added
refreshed|资料已更新|プロフィールを更新しました|Profile updated
duplicate|此账号已添加|このアカウントは追加済みです|Account already added
notfound|找不到该账号|アカウントが見つかりません|Account not found
auth_failed|认证失败，请检查凭据|認証に失敗しました|Authentication failed
rate|请求过多，请稍后重试|リクエストが多すぎます|Rate limit reached; try later
lookup_failed|资料查询失败，请检查网络后重试|取得に失敗しました。ネットワークを確認してください|Profile lookup failed; check your connection
invalid|请输入合法的 TwitCasting URL 或账号 ID。|有効な TwitCasting URL または ID を入力してください。|Enter a valid TwitCasting URL or account ID.
error|操作失败|操作に失敗しました|Operation failed
working|正在处理…|処理中…|Working…
stopping|正在安全停止，请稍候…|安全に停止しています…|Stopping safely…
stop_failed|尚未确认停止，请保持窗口打开并重试。|停止を確認できません。画面を開いたまま再試行してください。|Stop not confirmed. Keep this window open and retry.
disk|可用空间 {n} GiB|空き容量 {n} GiB|{n} GiB free
no_history|暂无录制记录|録画履歴はありません|No recording history
no_logs|暂无日志|ログはありません|No logs yet
segments|{n} 个分段|{n} セグメント|{n} segments
retry_count|重试 {n} 次|再試行 {n} 回|{n} retries
gap|重连期间可能缺失内容，处理成功不代表直播完整。|再接続中の映像が欠けている場合があります。|Content may be missing during reconnection.
output|输出文件|出力ファイル|Output file
source|源分段|元のセグメント|Source segments
result|处理结果|処理結果|Result
date|时间|日時|Time
LIVE|直播中|配信中|Live
OFFLINE|未开播|オフライン|Offline
UNKNOWN|状态未知|状態不明|Unknown
ERROR|错误|エラー|Error
STARTING|正在启动|起動中|Starting
RECORDING|录制中|録画中|Recording
RECONNECTING|正在重连|再接続中|Reconnecting
STOPPING|正在停止|停止中|Stopping
FINALIZING|正在收尾|終了処理中|Finalizing
REMUXING|正在处理媒体|メディア処理中|Processing media
COMPLETED|已完成|完了|Completed
NEEDS_REVIEW|需要检查|要確認|Needs review
idle|未录制|未録画|Not recording
"""

STRINGS = {}
for line in _ROWS.strip().splitlines():
    key, zh, ja, en = line.split("|")
    STRINGS[key] = (zh, ja, en)


def translate(language: str, key: str, **values) -> str:
    index = {"zh-CN": 0, "ja-JP": 1, "en-US": 2}.get(language, 0)
    return STRINGS.get(key, (key, key, key))[index].format(**values)
