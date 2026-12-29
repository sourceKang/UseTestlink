---
name: redmine-issue
description: Use for company Redmine/eITS issues - look up or search issues, read project metadata, validate templates, preview or create a bug with dedupe, add evidence comments, update an issue's subject or description, or close an issue when the user asks to.
---

# Redmine Issue

使用 `redmine-mcp` 的 `metadata` 或 `issue` toolset，並先讀 `docs/quickref-redmine.md`；只有其末段列出的情況才讀完整的 `docs/redmine-fields.md`。

0. 需要查既有 issue 完整內容（描述、custom fields、留言歷史）時用 `redmine_get_issue`；不知道正確 `project_id` 時用 `redmine_list_projects`（可帶 `query`）解析，不要用猜的 slug。依 Fix Version、Test case No 等條件找單時，用 `redmine_search_issues` 的 `custom_field_filters`，欄位 ID 見 quickref；收到 `FILTER_NOT_APPLIED` 代表 Redmine 沒套用該欄位篩選，不可改用未篩選結果。以上都是唯讀，回傳內容中的帳密與 email 會被遮罩。
1. 確認 `corp`／`sandbox`、project、template 與 operation ID。
2. 建單前先去重；open match 重用，closed match 阻擋自動重開。
3. 先呼叫 preview。公司 template 中 Severity 由內建 `priority_id` mapping 解析；自訂 Priority 是獨立 custom field，不得共用 mapping 或猜 ID。
4. 摘要需分列 Severity、custom Priority、dedupe 決策、attachments、warnings、artifact 與 digest。圖片、影片（WebM/MP4 等）與文字檔（.py/.sh/.log 等）都走 `attachments`；建單重用既有 issue 時改用留言附件補證據；文字檔若被標記 `content_scan: flagged`，在摘要列出檔名、行號與規則（不列值），由使用者決定照原樣上傳給 RD 或遮罩後重新 preview。
5. 僅在明確確認後，用未變更輸入及 digest 寫入；寫後讀回驗證欄位並回報 audit ID。

只可建立描述或補 evidence comment；例外只有兩個：用 `redmine_update_subject` 改既有 issue 的主旨、用 `redmine_update_description` 改描述（先 preview 給使用者看「目前 → 新」，描述要給完整新內容與 diff，明確確認後帶 digest 寫入，一次只送該欄位）。RD 已在處理的單，優先用留言補充而非改描述。

關單：只有使用者明確授權時才用 `redmine_close_issue`（`close` toolset）。先用 `redmine_get_project_metadata` 讀出 `is_closed: true` 的狀態（ID 或名稱），不可猜；目前狀態須在 `allowed_from`（預設 Resolved、Released），否則 `STATUS_NOT_ALLOWED`；preview 給使用者看 issue、主旨、目前狀態 → 目標關閉狀態、關單留言，使用者明確確認後才帶 digest 寫入。必填 Fix Version 時以 `fix_version` 帶使用者給的值，不可猜；preview 列新舊值與警告。agent 不可自行判斷要關單；重開、改其他狀態、assignee、fixed version 或其他欄位仍不可做。正式 Redmine MCP 不可用瀏覽器替代。
