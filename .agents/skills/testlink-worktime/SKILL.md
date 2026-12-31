---
name: testlink-worktime
description: Use for listing your own TestLink working hours (Other Tasks Submit, 工時), or for recording or correcting one entry after the user confirms the preview.
---

# TestLink 工時（Other Tasks）

使用 `testlink-mcp` 的 `worktime` toolset。欄位與錯誤碼的細節見 `docs/testlink-mcp-v2.md` 的 Working Hours and Release Note Lists。

查詢用 `testlink_list_other_tasks`：`start_date` 與 `end_date` 一起給，或都不給（最近 7 天）。

新增或修正用 `testlink_submit_other_task`，每次一筆：

1. 日期、`task_type`、工時（小時）、project、plan、標題都由使用者提供或確認；缺少就問，不可自行猜測或補滿工時。使用者要求代擬時，可依工作紀錄草擬，並標明哪些時數是估計。`task_type` 為 3、4 時標題填 case ID；Off 不填 project、plan、標題。同一天的內容先依類型分好（自動化腳本用 3、新增或修改 TC 用 4，其餘用 1）再預覽，避免寫入後重做。
2. 產生 preview，向使用者列出：要寫入的內容、當天已有的紀錄、寫入前後總工時、可能重複的項目、`side_effects`（TestLink 可能和網頁一樣寄出通知信）與警告。
3. 使用者明確確認後，以相同輸入、未變更的 `preview_digest`、`write=true` 寫入一次。多筆就各自預覽，在同一輪送出，一次列給使用者確認；確認後先寫第一筆，成功再同一輪送出其餘各筆。
4. 結果須為 `verified`；這已是讀回核對，不必再查一次。回 `OTHER_TASK_INDETERMINATE` 或 `OTHER_TASK_READBACK_MISMATCH` 時不可重送，先用 `testlink_list_other_tasks` 查當天紀錄並回報使用者。

修正既有紀錄帶 `task_id` 與該筆目前的日期（`submit_date`），只帶要改的欄位：工時、標題、說明、`rm_id`、`task_type`、plan（`project` 與 `plan` 一起給）、日期（`new_submit_date`）。改日期時預覽會列出新舊兩天的總工時，都要給使用者看。API 不能刪除紀錄；與 Off 互轉，或已連動 Redmine 的紀錄，請使用者到網頁操作。

不更新 Redmine，也不替他人登記。回 `CONFIG_MISSING` 時請使用者自行補設定，不要讀取或修改 env 檔，也不要改用瀏覽器送表單。
