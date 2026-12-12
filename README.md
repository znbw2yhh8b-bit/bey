# BEY Fare Tracker

Tracks Paris (PAR) to Beirut (BEY) round-trip fares for summer, Christmas and Easter, logs them daily on a tiered schedule, shows a dashboard, and alerts you on Telegram.

## Setup (free, no tokens)
1. Create a GitHub repo and upload this folder.
2. Settings > Pages: deploy from branch `main`, folder `/ (root)`.
3. Settings > Actions > General > Workflow permissions: choose "Read and write".
4. Actions tab > collect-fares > Run workflow. Check the log for "done; N alerts; N rows".

Optional later: add `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID` secrets for alerts. To use the paid Apify provider instead, set `"provider": "apify"` in `config.json` and add an `APIFY_TOKEN` secret.

## Edit
- `config.json`: target dates per window (add more years as lists), stay length, sample offsets, alert threshold.
- `proxy.csv`: add 12 rows `month,volume` from Eurostat/DGAC for the seasonality chart.

## Notes
- Schedule: weekly if >180 days out, every 3 days at 90-180, daily under 90.
- The free provider scrapes Google Flights and was not testable against the live site. If the log shows `fetch failed` or 0 rows, Google may be blocking GitHub's servers; switch to Apify or ask for help.
- Local test without spending anything: `MOCK=1 python collector.py`.
- Before each season's target date passes, add next year's date in `config.json`.
