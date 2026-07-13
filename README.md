# line-reaper

LINE 群組聊天監控機器人：被動記錄群組訊息，主動掃描出「待辦事項」並推播提醒主管；主管也可以直接私訊機器人查詢目前現況。

## 架構一覽

```
LINE群組訊息 → /webhook (FastAPI, <1s回應, 不call LLM)
             → 寫入 SQLite (rooms/messages)

cron定期執行:
  jobs/run_alert_scan.py    抓還沒分類過的訊息 → 按房間batch丟LLM分類 → 推播待辦提醒
  jobs/run_daily_summary.py 產生每個房間的每日摘要 → 推播

主管私訊機器人任意文字 → 即時回覆目前開放中的待辦事項 + 最新摘要 (不call LLM)
```

LLM provider 支援 Anthropic 或 OpenAI 二選一，自動偵測環境變數（見下方設定說明）。

## 前置需求

- Python 3.12+
- [uv](https://docs.astral.sh/uv/)（Python 套件/環境管理工具）
- 一個 LINE Official Account + Messaging API channel（[LINE Developers Console](https://developers.line.biz/console/) 建立）
- Anthropic 或 OpenAI 的 API key（擇一即可）
- 本機對外的 tunnel 工具：[ngrok](https://ngrok.com/download) 或 [cloudflared](https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/downloads/)（開發階段用，正式環境請改用有固定網域的正式部署）

## 1. Clone + 安裝依賴

```bash
git clone <this-repo-url>
cd line-reaper
uv sync --all-extras   # 安裝 production + dev(pytest等) 依賴
```

## 2. 設定環境變數

```bash
cp .env.example .env
```

編輯 `.env`：

| 變數 | 說明 |
|---|---|
| `LINE_CHANNEL_ID` | LINE Developers Console → Messaging API channel → Basic settings |
| `LINE_CHANNEL_SECRET` | 同上 → Basic settings → Channel secret |
| `LINE_CHANNEL_ACCESS_TOKEN` | 同上 → Messaging API → Channel access token（長期）發行後貼上 |
| `ANTHROPIC_API_KEY` | 要用 Claude 的話填這個 |
| `OPENAI_API_KEY` | 要用 OpenAI 的話填這個（兩個LLM key填一個就好） |
| `LLM_PROVIDER` | 留空自動偵測（兩個都填的話 anthropic 優先）；要強制指定就填 `anthropic` 或 `openai` |
| `LLM_MODEL` | 留空用預設 model（`app/services/classifier.py` 裡的 `DEFAULT_ANTHROPIC_MODEL`/`DEFAULT_OPENAI_MODEL`）；要換別的可以手動填，但建議用下方的設定精靈選，不用自己打字怕拼錯 |
| `MANAGER_ROLE` | 你的職位角色（例如「業務部經理」「IT維運主管」），會帶進待辦事項判斷的 prompt，讓 LLM 依你的角色判斷「這算不算我該處理的事」而不是套死一種（如系統故障）標準。留空 = 用通用判斷 |
| `MANAGER_REGISTRATION_SECRET` | 自己設一個密語，主管私訊機器人打這個字串才能註冊成主管。**留空的話主管註冊功能整個關閉**（安全預設值） |
| `DB_PATH` | 留空預設 `line_reaper.db` |

### 用互動精靈設定 `.env`（可選，取代手動編輯）

```bash
uv run python -m jobs.configure
```

會讀目前的 `.env`（沒有就當作全空），每個欄位可以按 Enter 保留原值或輸入新的；`LLM_PROVIDER`/`LLM_MODEL` 是選單式選擇，不會打錯字。最後會列出即將寫入的內容（密鑰類欄位會遮蔽顯示）再要求確認才真的寫檔。之後要改設定，隨時重跑這支即可。

`DB_PATH` 沒填的話預設 `line_reaper.db`（SQLite 檔案，跑起來自動建表，不用手動 migrate）。

## 3. 跑測試（確認環境沒問題）

```bash
uv run pytest -q
```

應該全綠（147 個測試，含 unit/integration/e2e）。

## 4. 啟動 FastAPI server

```bash
uv run uvicorn app.main:app --host 0.0.0.0 --port 8000
```

驗證：`curl http://localhost:8000/healthz` 應回 `{"status":"ok"}`。

## 5. 開 tunnel 讓 LINE 打得到你的 webhook

開發階段用 ngrok 或 cloudflare quick tunnel 都可以，二選一：

**Cloudflare（免費、無帳號即可用，但網址每次重啟都會換）**

```bash
cloudflared tunnel --url http://localhost:8000
```

Log 裡會印出類似 `https://xxxx-xxxx-xxxx-xxxx.trycloudflare.com` 的網址，記下來。**每次重開這個 tunnel 網址都會變**，換了要回 LINE Console 重新填 webhook URL。

**ngrok（如果你有固定的免費靜態網域）**

```bash
ngrok http --domain=<你的固定網域> 8000
```

網址固定，重啟不用重填 webhook URL。免費版同時只能開一條 tunnel。

## 6. 設定 LINE Webhook

LINE Developers Console → 你的 channel → Messaging API 分頁 → Webhook settings：

1. Webhook URL 填 `https://<你的tunnel網址>/webhook`
2. 按 **Verify**，應顯示 Success
3. **Use webhook** 開關打開
4. 建議關閉 **Auto-reply messages**（避免LINE官方預設自動回覆干擾）

## 7. 註冊主管

1. 用手機掃 QR Code（LINE Developers Console 上找得到）加機器人好友
2. 私訊機器人，輸入 `.env` 裡設的 `MANAGER_REGISTRATION_SECRET` 字串（要完全一致）
3. 收到「已註冊為主管，之後可直接私訊查詢待辦事項。」即成功
4. 之後私訊機器人任意文字，會直接回覆目前開放中的待辦事項 + 最新摘要

**安全設計**：加好友（FOLLOW）本身不會自動變主管——這是任何陌生人都能做的公開動作。只有對到密語的 1:1 私訊才能註冊，避免陌生人偷看公司待辦事項。

## 8. 把機器人加進要監控的群組

LINE Official Account Manager（[manager.line.biz](https://manager.line.biz)）→ 你的官方帳號 → 設定 → 回應設定，確認允許加入群組聊天，接著在手機LINE把機器人邀進要監控的群組即可（機器人加入時會自動嘗試抓取群組名稱）。

## 9. 排程兩支背景 job

用 crontab（`crontab -e`）或任何排程器排：

```cron
*/10 * * * *  cd /path/to/line-reaper && uv run python -m jobs.run_alert_scan >> /var/log/line-reaper-alert.log 2>&1
0 20 * * *    cd /path/to/line-reaper && uv run python -m jobs.run_daily_summary --date $(date +\%Y-\%m-\%d) >> /var/log/line-reaper-summary.log 2>&1
```

`run_alert_scan` 抓的是「還沒被分類過」的訊息（`messages.classified_at IS NULL`），不是固定時間窗，所以排多勤都不會漏訊息也不會重複分類同一則。每個房間每次 scan 預設最多處理 200 則未分類訊息（`--max-batch-size` 可調），避免斷線很久之後恢復時，一次把整批積壓訊息塞進同一個LLM call。

兩支都支援 `--dry-run`：只讀資料庫、不呼叫LLM、不推播、也不會標記訊息為已分類，可以先手動跑一次確認邏輯正常再排程：

```bash
uv run python -m jobs.run_alert_scan --dry-run
uv run python -m jobs.run_daily_summary --date 2026-07-13 --dry-run
```

## 專案結構

```
app/
  main.py            FastAPI 入口
  config.py          .env → Settings
  line/               LINE webhook簽章驗證 / event解析 / Messaging API封裝
  api/                /webhook, /healthz
  models/domain.py    共用 pydantic schema
  repositories/       SQLite CRUD
  db/                  連線管理 + schema.sql
  services/
    ingestion.py       事件 → 寫入 rooms/messages
    alerting.py         規則prescreen → LLM分類 → action_items狀態機 → 推播
    classifier.py       LLM wrapper (Anthropic/OpenAI雙provider)
    summarizer.py        每日房間摘要生成
    notifier.py           組推播文字 + 呼叫LINE API
    query.py               主管1:1查詢，直接組DB內容回答
jobs/
  run_alert_scan.py     CLI: 定期掃描並推播待辦提醒
  run_daily_summary.py  CLI: 產生並推播每日摘要
tests/                  unit / integration / e2e
```
