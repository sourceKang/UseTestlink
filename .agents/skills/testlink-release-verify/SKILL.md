---
name: testlink-release-verify
description: Use for listing TestLink release notes assigned to you (Release Note Verify), or for submitting one verify result, which also closes, returns or sets Pending the linked issue, after the user confirms the preview.
---

# TestLink Release Note Verify

使用 `testlink-mcp` 的 `release-verify` toolset，另需 `redmine-mcp` 查 issue 狀態。欄位與錯誤碼的細節見 `docs/testlink-mcp-v2.md` 的 Submitting a release note result。

查詢用 `testlink_list_release_notes`，未驗證的加 `pending_only=true`；全文用 `release_note_id` 搭配 `include_details=true`。

回填用 `testlink_submit_release_note_result`，**每次只送一筆**，TestLink 會連帶改 issue：

| `status` | 意義 | issue |
|---|---|---|
| `p` | Pass | 關閉 |
| `f` | Fail | 退回 |
| `a` | Waived，限 Fix 項目 | Pending |
| `x` | Can't be verified | 關閉（沒有驗證也會關） |

1. 驗證結果、執行時間（分鐘）與 notes 由使用者決定；agent 可以整理證據，不可自行判定 Pass 或 Fail。
2. 產生 preview，再依 `pre_write_checks` 用 `redmine_get_issue` 查 issue 目前狀態。查不到就說明，不可略過。issue 尚未 release 時 TestLink 會拒絕寫入結果（HTTP 409），先告知使用者，不要送出。
3. 向使用者列出：release note、issue 與主旨、目前狀態 → 影響、會一併寫入結果的 TC、notes（也會寫進 issue）、執行時間、`side_effects`（每次都新增一筆執行記錄；TestLink 可能和網頁一樣寄出通知信）與警告。
4. 使用者對這一筆明確確認後，以相同輸入、未變更的 `preview_digest`、`write=true` 寫入一次。不可把一次確認套用到其他項目。
5. 結果須為 `verified`，回報 `issue` 的實際狀態。回 `RELEASE_NOTE_INDETERMINATE`、`RELEASE_NOTE_READBACK_MISMATCH` 或 `RELEASE_NOTE_ISSUE_MISMATCH` 時不可重送，先查 release note 與 issue 再回報使用者；不可改用 `redmine_close_issue` 補關單，除非使用者另行確認。

不帶 `status` 只更新 notes；Retest 項目只能這樣用。指派項目給他人不支援。回 `CONFIG_MISSING` 時請使用者自行補設定，不要讀取或修改 env 檔，也不要改用瀏覽器送表單。
