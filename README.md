# Apps Script × playwright-cli 技術與踩雷整理

TVCA 公關組做「活動報到 Web App」「Dashboard 每日自動填表」「填表監控視窗」時累積的技術做法和踩過的坑。
不含任何系統的連線資訊，是拿來**做自己的專案時參考**的。

| 檔案 | 內容 |
|---|---|
| `NOTES.md` | 主文件：Apps Script 的寫法（網頁應用程式、密碼、多台同時寫入、斷線補送、定時觸發、doPost）、本機測試、playwright-cli 自動化（部署 Apps Script、實機測試、讀後台自動填表、登入處理）、排程與監控、Windows 注意、檢查清單 |
| `examples/gas_ui.py` | 用 playwright-cli 把程式上傳到 Apps Script 編輯器、逐字比對、部署新版本 |
| `examples/e2e.py` | 用 playwright-cli 登入已部署的網頁應用程式，跑測試腳本 |
| `examples/secret.py` | 密碼存取：Mac 鑰匙圈／Windows 認證管理員 |

## 拿到這份、之後更新

這是私人 repo，要先請擁有者把你的 GitHub 帳號加成協作者（Settings → Collaborators），收到邀請信按接受。
Windows 要先裝 Git（`winget install Git.Git`）；第一次 clone 會跳瀏覽器要你登入 GitHub。

```
git clone https://github.com/d26426611/tvca-appsscript-notes.git docs/appsscript-notes   # 在你的專案資料夾裡執行
git -C docs/appsscript-notes pull                                                          # 之後拿最新版
```

不要直接改 clone 下來的檔案（pull 時會衝突）；有新的坑或做法，告訴擁有者補進來。

## 怎麼用

放進你的專案後（上面的 `docs/appsscript-notes/`），在專案的 `CLAUDE.md` 加一行：

```
做 Apps Script、試算表自動化、playwright-cli 相關的事之前，先讀 docs/appsscript-notes/NOTES.md。
```

要用範例腳本時，叫 Claude Code 複製到專案的 `dev/` 再照你的專案改。三支在 Mac 上實測過，Windows 上還沒實際跑過。

整理日期：2026-12-01
