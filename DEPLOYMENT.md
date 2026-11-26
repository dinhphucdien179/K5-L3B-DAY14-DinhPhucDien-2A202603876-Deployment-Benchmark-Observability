# Deployment Information

## Public URL
https://agent-production-4411633f.up.railway.app

## Platform
Railway: project `k5-day14-agent`, environment `production`, gồm 2 service:

- `agent`: agent Part 6, build từ `06-lab-complete/Dockerfile` (multi-stage, `python:3.11-slim`, user non-root, uvicorn 2 worker). Cấu hình build/deploy ở `06-lab-complete/railway.toml` (`builder = "DOCKERFILE"`, `healthcheckPath = "/health"`). Deploy bằng `railway up . --path-as-root --service agent` chạy trong `06-lab-complete/`.
- `Redis`: Redis của Railway, chứa state rate limit và cost guard. Agent nối tới qua mạng nội bộ (`redis.railway.internal`).

## Test Commands

Đặt `BASE=https://agent-production-4411633f.up.railway.app` và `AGENT_API_KEY=<key đã đặt trên Railway>`. 4 lệnh dưới chỉ in mã HTTP nên chụp màn hình không lộ key.

```bash
curl -sS -o /dev/null -w '%{http_code}\n' "$BASE/health"     # 200
curl -sS -o /dev/null -w '%{http_code}\n' "$BASE/ready"      # 200
curl -sS -o /dev/null -w '%{http_code}\n' -X POST "$BASE/ask" -H 'Content-Type: application/json' -d '{"question":"Hello"}'   # 401
curl -sS -o /dev/null -w '%{http_code}\n' -X POST "$BASE/ask" -H 'Content-Type: application/json' -H "X-API-Key: $AGENT_API_KEY" -d '{"question":"Hello"}'   # 200
```

Kết quả em chạy ngày 26/11/2026: `200`, `200`, `401`, `200`.

### Health Check
```bash
curl https://agent-production-4411633f.up.railway.app/health
# {"status":"ok","uptime_seconds":31.0,"environment":"production"}
```

### API Test (with authentication)
```bash
curl -X POST https://agent-production-4411633f.up.railway.app/ask \
  -H "X-API-Key: YOUR_KEY" \
  -H "Content-Type: application/json" \
  -d '{"user_id": "test", "question": "What is deployment?"}'
# {"question":"What is deployment?","answer":"Deployment là quá trình đưa code từ máy bạn lên server để người khác dùng được.","usage":{"input_tokens":4,"output_tokens":19,"cost_usd":1.2e-05}}
```

### Rate limit (10 request/phút cho mỗi API key)
```bash
for i in $(seq 1 12); do curl -s -o /dev/null -w '%{http_code} ' -X POST "$BASE/ask" \
  -H 'Content-Type: application/json' -H "X-API-Key: $AGENT_API_KEY" -d "{\"question\":\"Test $i\"}"; done
# 200 200 200 200 200 200 200 200 429 429 429 429   (2 request trước đó + 8 = 10/phút)
# response 429 có header: retry-after: 22, x-ratelimit-limit: 10, x-ratelimit-remaining: 0
```

### Script chấm với URL public
```bash
cd 06-lab-complete && python check_production_ready.py --public-url https://agent-production-4411633f.up.railway.app
# ✅ Public URL: GET https://agent-production-4411633f.up.railway.app/health → 200
# Result: 12/12 tiêu chí đạt · 44/44 checks passed — PASS 12/12
```

## Environment Variables Set

Đặt trên Railway cho service `agent` (không có giá trị nào nằm trong code hay trong repo):

- `PORT`: Railway tự cấp (8080); CMD của Dockerfile lắng nghe `${PORT:-8000}`
- `ENVIRONMENT=production`: tắt `/docs` và `/openapi.json`
- `AGENT_API_KEY`: chuỗi ngẫu nhiên 43 ký tự (`secrets.token_urlsafe(32)`), đặt bằng `railway variable set AGENT_API_KEY --stdin` nên không hiện trên dòng lệnh
- `REDIS_URL=${{Redis.REDIS_URL}}`: biến tham chiếu tới service Redis, không chép mật khẩu
- `RATE_LIMIT_PER_MINUTE=10`
- `DAILY_BUDGET_USD=1.0`
- `MONTHLY_BUDGET_USD=10.0`
- `LOG_LEVEL=INFO`

## Screenshots
- [Deployment dashboard](screenshots/dashboard.png)
- [Service running](screenshots/running.png)
- [Test results](screenshots/test.png)
- [Environment variables trên Railway (giá trị bị che)](screenshots/variables.png)
