# Day 14 Lab - Mission Answers

Mọi output dưới đây là output thật em chạy ngày 26/11/2026 trên Ubuntu 24.04, Python 3.12 (conda env AI20k, đúng bản pin trong `requirements.txt` của từng phần), Docker 29.10.0 + Compose v5.8.0. Token và API key đã được che.

## Part 1: Localhost vs Production

### Exercise 1.1: Anti-patterns found

Trong `01-localhost-vs-production/develop/app.py`:

1. **Secret hardcode trong code** (dòng 17–18): `OPENAI_API_KEY = "sk-hardcoded-..."` và `DATABASE_URL` chứa luôn mật khẩu `password123`. Push lên GitHub là lộ key ngay, và đổi key thì phải sửa code.
2. **Log ra secret** (dòng 33–34, 38): `print(f"[DEBUG] Using key: {OPENAI_API_KEY}")`. Khi chạy thật, log in nguyên key (output ở 1.2). Log thường được gửi sang hệ thống khác nên secret lan rộng hơn nữa.
3. **Không có config management** (dòng 21–22): `DEBUG = True`, `MAX_TOKENS = 500` cố định trong code, không đổi được theo môi trường.
4. **Không có health check**: không có `/health` hay `/ready` (gọi thử trả 404), nên platform không biết lúc nào phải restart hoặc ngừng gửi traffic.
5. **Host và port cố định** (dòng 51–52): `host="localhost"` thì trong container không ai gọi vào được; `port=8000` cứng, trong khi Railway/Render cấp port qua biến `PORT`.
6. **`reload=True` luôn bật** (dòng 53): chế độ dev theo dõi file và restart process, tốn tài nguyên và có thể restart giữa chừng.
7. **Dùng `print()` thay vì logging có cấu trúc**, và không xử lý shutdown: tắt là cắt ngang mọi request đang chạy.

### Exercise 1.2: Chạy basic version

```text
$ curl -X POST "http://localhost:8000/ask?question=Hello"
{"answer":"Đây là câu trả lời từ AI agent (mock). Trong production, đây sẽ là response từ OpenAI/Anthropic."}
[HTTP 200]

$ curl -X POST http://localhost:8000/ask -H 'Content-Type: application/json' -d '{"question": "Hello"}'
{"detail":[{"type":"missing","loc":["query","question"],"msg":"Field required","input":null}]}
[HTTP 422]

$ curl http://localhost:8000/health
{"detail":"Not Found"}
[HTTP 404]
```

Log của app trong lúc đó in luôn key:

```text
[DEBUG] Got question: Hello
[DEBUG] Using key: sk-hardcoded-fake-key-never-do-this
[DEBUG] Response: Đây là câu trả lời từ AI agent (mock). Trong production, đây sẽ là response từ OpenAI/Anthropic.
```

App chạy được, nhưng chưa sẵn sàng cho production: lộ secret, không có health check, chỉ nghe trên localhost.

### Exercise 1.3: Comparison table

| Feature | Develop | Production | Why Important? |
|---------|---------|------------|----------------|
| Config | Hardcode trong code (`DEBUG`, `MAX_TOKENS`, key, DB URL) | `config.py` đọc biến môi trường, có `validate()` (production bắt buộc `AGENT_API_KEY`) | Đổi môi trường dev/staging/production không phải sửa code; secret không nằm trong git |
| Secret | Key trong code và bị in ra log | Đọc từ env, không log secret | Lộ key là mất tiền và phải thu hồi key |
| Host / Port | `localhost:8000` cố định | `0.0.0.0` + biến `PORT` | Trong container phải nghe `0.0.0.0`; platform cấp `PORT` |
| Health check | Không có (`/health` trả 404) | `/health` (liveness) + `/ready` (readiness) | Platform biết khi nào restart, load balancer biết khi nào gửi traffic |
| Logging | `print()` | Log qua `logging` theo format JSON | Log có cấu trúc thì lọc, tìm, đếm được |
| Shutdown | Đột ngột, `reload=True` | `lifespan` + uvicorn xử lý SIGTERM | Deploy hay scale không làm rớt request đang chạy |
| Input | `question` qua query string | Body JSON, thiếu `question` thì 422 | API rõ ràng, validate được |

Em chạy thử bản production rồi gửi SIGTERM 50 ms sau một request:

```text
$ curl http://localhost:8000/health
{"status":"ok","uptime_seconds":0.3,"version":"1.0.0","environment":"development","timestamp":"2026-11-26T08:44:49.678034+00:00"}
$ curl http://localhost:8000/ready
{"ready":true}
$ curl -X POST http://localhost:8000/ask -H 'Content-Type: application/json' -d '{"question": "Hello"}'
{"question":"Hello","answer":"Agent đang hoạt động tốt! (mock response) Hỏi thêm câu hỏi đi nhé.","model":"gpt-4o-mini"}
# gửi 1 request "Long task" rồi gửi SIGTERM sau 50 ms
{"question":"Long task","answer":"Tôi là AI agent được deploy lên cloud. Câu hỏi của bạn đã được nhận.","model":"gpt-4o-mini"}
[HTTP 200] (request đang chạy lúc SIGTERM)
process còn sống sau SIGTERM? no
```

Khi chạy thật, em thấy bản production vẫn còn 3 lỗi mà chỉ đọc code thì khó thấy:

1. **Log JSON không in ra dòng nào** nếu không đặt `OPENAI_API_KEY`. `Settings().validate()` gọi `logging.warning(...)` lúc import `config.py`, việc đó tự cấu hình root logger ở mức WARNING, nên lệnh `logging.basicConfig(level=INFO, ...)` chạy sau trong `app.py` không còn tác dụng. Em kiểm bằng cách chạy lại với `OPENAI_API_KEY=dummy-for-test`: log INFO hiện ra đầy đủ.
2. **"JSON log" không phải JSON hợp lệ**: format `'{"time":"%(asctime)s",...,"msg":"%(message)s"}'` lồng chuỗi `json.dumps(...)` vào trong `"msg":"..."` mà không escape dấu nháy, nên ra dòng như `"msg":"{"event": "startup", ...}"`, `json.loads` sẽ lỗi.
3. **Handler SIGTERM tự viết không phải thứ làm tắt êm.** Dòng `Received SIGTERM — initiating graceful shutdown` in ra **sau** `Shutdown complete`. Uvicorn tự giữ SIGTERM, tắt êm xong rồi mới phát lại tín hiệu cho handler cũ. Ngoài ra `cp .env.example .env` (như CODE_LAB hướng dẫn) cũng không có tác dụng, vì không chỗ nào trong code gọi `load_dotenv`.

Ở Part 6 em tránh cả 3 lỗi này: log tự `json.dumps` cả bản ghi, logger riêng không phụ thuộc root logger, và không tự cài handler SIGTERM.

## Part 2: Docker

### Exercise 2.1: Dockerfile questions

Trong `02-docker/develop/Dockerfile`:

1. **Base image:** `python:3.11`, bản Debian đầy đủ có sẵn Python, pip, compiler và nhiều thư viện hệ thống. Tiện nhưng nặng: image em build ra chiếm 1,67 GB.
2. **Working directory:** `/app`. Các lệnh `COPY`, `RUN`, `CMD` sau đó chạy tương đối với thư mục này.
3. **Vì sao `COPY requirements.txt` trước:** Docker cache theo từng layer và chỉ build lại từ layer đầu tiên có input thay đổi. Copy riêng `requirements.txt` rồi `pip install` thì khi chỉ sửa code (`app.py`), layer cài thư viện vẫn dùng cache, không phải cài lại từ đầu. Nếu `COPY . .` trước thì sửa bất kỳ file nào cũng phải cài lại toàn bộ thư viện.
4. **CMD vs ENTRYPOINT:** `CMD` là lệnh mặc định, bị thay thế khi chạy `docker run image <lệnh khác>`. `ENTRYPOINT` là chương trình cố định của container, tham số của `docker run` được nối vào sau nó. Hay dùng kết hợp: `ENTRYPOINT ["python"]` + `CMD ["app.py"]`.

### Exercise 2.2: Build và run

```text
$ docker build -f 02-docker/develop/Dockerfile -t my-agent:develop .
$ docker run -d --rm --name k5-p2-develop -p 8000:8000 my-agent:develop
$ curl -X POST "http://localhost:8000/ask?question=What%20is%20Docker%3F"
{"answer":"Container là cách đóng gói app để chạy ở mọi nơi. Build once, run anywhere!"}
[HTTP 200]
$ curl http://localhost:8000/health
{"status":"ok","uptime_seconds":0.4,"container":true}
[HTTP 200]
```

### Exercise 2.3: Image size comparison

```text
$ docker images my-agent
IMAGE               ID             DISK USAGE   CONTENT SIZE   EXTRA
my-agent:advanced   7fae28ef421a        240MB         57.4MB
my-agent:develop    1fa8bec508da       1.67GB          426MB

$ docker image inspect -f '{{.Size}}' my-agent:develop     → 1667796305 bytes
$ docker image inspect -f '{{.Size}}' my-agent:advanced    → 239815377 bytes
```

- Develop: 1,67 GB (disk usage), 426 MB (content size, các layer đã nén)
- Production (advanced): 240 MB (disk usage), 57,4 MB (content size)
- Difference: nhỏ hơn **85,6%** theo disk usage (tính từ số byte), **86,5%** theo content size

Docker 29 (image store containerd) hiện 2 cột: DISK USAGE là dung lượng trên đĩa, CONTENT SIZE là tổng các layer nén (lượng phải tải khi pull). Em so cả hai và ra cùng một kết luận.

- **Stage 1 (builder):** từ `python:3.11-slim`, cài `gcc`, `libpq-dev` để build được các thư viện cần biên dịch, rồi `pip install --user` vào `/root/.local`.
- **Stage 2 (runtime):** từ một `python:3.11-slim` sạch, tạo user `appuser` (không phải root), chỉ copy `/root/.local` từ builder cùng `main.py` và `utils/`, đặt `HEALTHCHECK`, chạy uvicorn 2 worker.
- **Vì sao nhỏ hơn:** image cuối không chứa compiler, header file, cache của apt và pip từ stage builder, và base là bản `slim` thay vì bản đầy đủ. Stage builder bị bỏ đi sau khi build. Một điểm phụ: `requirements.txt` của phần này chỉ có fastapi/uvicorn (đều có wheel sẵn) nên `gcc`, `libpq-dev` ở builder thực ra không cần, chỉ làm build lâu hơn chứ không làm image cuối lớn hơn.

### Exercise 2.4: Docker Compose stack

```text
                 ┌──────────── mạng bridge "internal" (172.18.0.0/16) ────────────┐
 client ──:80──▶ │ nginx (reverse proxy, limit_req 10 r/s, security headers)       │
                 │   │ proxy_pass http://agent_backend                             │
                 │   ▼                                                              │
                 │ agent:8000 (FastAPI, 2 worker) ──▶ redis:6379  (cache/session) │
                 │                                 └─▶ qdrant:6333 (vector DB)    │
                 └─────────────────────────────────────────────────────────────────┘
```

Stack gồm 4 service: `agent`, `redis`, `qdrant`, `nginx`. Chỉ Nginx mở cổng ra ngoài (80/443); agent, redis, qdrant chỉ nằm trong mạng `internal` và gọi nhau bằng tên service qua DNS của Docker. `depends_on` kèm `condition: service_healthy` bắt agent chờ redis và qdrant healthy rồi mới khởi động. Khi đọc code em thấy `main.py` của agent thực ra không dùng redis hay qdrant (chỉ nhận biến `REDIS_URL`, `QDRANT_URL`). Hai service này có mặt để minh hoạ cách dựng stack đầy đủ.

```text
$ docker compose -p k5-day14-docker up -d --build
SERVICE   IMAGE                   STATUS                            PORTS
agent     k5-day14-docker-agent   Up 2 seconds (health: starting)   8000/tcp
nginx     nginx:alpine            Up 2 seconds                      0.0.0.0:80->80/tcp, 0.0.0.0:443->443/tcp
qdrant    qdrant/qdrant:v1.9.0    Up 12 seconds (healthy)           6333-6334/tcp
redis     redis:7-alpine          Up 13 seconds (healthy)           6379/tcp

$ curl -i http://localhost/health
HTTP/1.1 200 OK
Server: nginx
X-Frame-Options: DENY
X-Content-Type-Options: nosniff
X-XSS-Protection: 1; mode=block

{"status":"ok","uptime_seconds":8.8,"version":"2.0.0","timestamp":"2026-11-26T09:06:23.791765"}

$ curl -X POST http://localhost/ask -H 'Content-Type: application/json' -d '{"question": "Explain microservices"}'
{"answer":"Đây là câu trả lời từ AI agent (mock). Trong production, đây sẽ là response từ OpenAI/Anthropic."}
[HTTP 200]
```

Em dùng `-p k5-day14-docker` vì 3 thư mục `production` (Part 2, 5, 7) trùng tên project mặc định. Log của agent ở stack này lặp lại lỗi JSON không hợp lệ giống Part 1 (`"msg":"{"event": "request", "q_len": 2}"`).

## Part 3: Cloud Deployment

### Exercise 3.1: Railway deployment

- **URL:** https://agent-production-4411633f.up.railway.app
- **Thứ được deploy:** chính agent Part 6 (thư mục `06-lab-complete/`, build bằng `Dockerfile` của Part 6), kèm một service Redis trên Railway.
- **Cách làm:** `railway init` tạo project `k5-day14-agent` → `railway add --database redis` → `railway add --service agent` → đặt biến cho service `agent`. `AGENT_API_KEY` truyền qua `--stdin` để key không hiện trên dòng lệnh; `REDIS_URL='${{Redis.REDIS_URL}}'` tham chiếu sang service Redis qua mạng nội bộ `redis.railway.internal`; thêm `ENVIRONMENT=production`, `RATE_LIMIT_PER_MINUTE=10`, `DAILY_BUDGET_USD=1.0`, `MONTHLY_BUDGET_USD=10.0`, `LOG_LEVEL=INFO`. Sau đó `railway up . --path-as-root --service agent` và `railway domain --port 8080`. Railway cấp `PORT=8080`, CMD của Dockerfile đọc `${PORT:-8000}` nên tự nghe đúng cổng.
- **4 lệnh tự kiểm ở CP6:**

```text
$ curl -sS -o /dev/null -w '%{http_code}\n' "$BASE/health"     → 200
$ curl -sS -o /dev/null -w '%{http_code}\n' "$BASE/ready"      → 200
$ curl ... -X POST "$BASE/ask" (không có key)                  → 401
$ curl ... -X POST "$BASE/ask" -H "X-API-Key: $AGENT_API_KEY"  → 200
```

- Rate limit trên cloud: 12 request liên tiếp ra `200 ×8` rồi `429 ×4` (8 request cộng 2 request kiểm trước đó là đủ 10/phút), header `retry-after: 22`, `x-ratelimit-limit: 10`. Điều này chứng tỏ state nằm chung trong Redis của Railway.
- `python check_production_ready.py --public-url https://agent-production-4411633f.up.railway.app` → `✅ Public URL: GET .../health → 200`, `PASS 12/12`.
- Screenshot: [Deployment dashboard](screenshots/dashboard.png) · [Service running](screenshots/running.png) · [Test results](screenshots/test.png) · [Biến môi trường trên Railway](screenshots/variables.png)

### Exercise 3.2: So sánh `railway.toml` với `render.yaml`

Em viết cả hai file cho agent Part 6 (`06-lab-complete/railway.toml`, `06-lab-complete/render.yaml`), deploy thật bằng Railway, còn Render để làm phương án thay thế.

| | `railway.toml` | `render.yaml` (Blueprint) |
|---|---|---|
| Phạm vi | Cấu hình build/deploy của **một** service: `builder = "DOCKERFILE"`, `healthcheckPath`, `healthcheckTimeout`, restart policy, `drainingSeconds` | Mô tả **cả hạ tầng**: web service (`runtime: docker`, `plan`, `region`) và Key Value (Redis) trong cùng một file |
| Redis | Tạo riêng bằng `railway add --database redis`, nối bằng biến tham chiếu `${{Redis.REDIS_URL}}` | Khai trong file (`type: keyvalue`, `ipAllowList: []`), web service lấy URL bằng `fromService: {type: keyvalue, property: connectionString}` |
| Secret | Không nằm trong file; đặt bằng CLI/dashboard (`railway variable set --stdin`) | Khai trong file nhưng không ghi giá trị: `generateValue: true` (Render tự sinh) hoặc `sync: false` (nhập trên dashboard) |
| Monorepo | `railway up` chạy ngay trong `06-lab-complete/` (`--path-as-root`) | `rootDir: 06-lab-complete`; `dockerfilePath`, `dockerContext` tính từ `rootDir`; chọn Blueprint Path khi tạo |
| Healthcheck | Theo tài liệu Railway, chỉ gọi lúc deploy để quyết định có chuyển traffic sang bản mới hay không, không giám sát liên tục | `healthCheckPath` của web service |
| Định dạng | TOML; Railway báo config-as-code đã deprecated, file cũ chỉ còn hiệu lực tới 01/12/2026 (nên chuyển sang IaC `.railway/railway.ts`) | YAML Blueprint |

Tóm lại, `railway.toml` chỉ là "cách build và chạy một service", còn `render.yaml` gần với infrastructure-as-code hơn: đọc một file là dựng lại được cả agent lẫn Redis.

### Exercise 3.3: Cloud Run CI/CD pipeline

`cloudbuild.yaml` chạy 4 bước nối tiếp, bước sau chỉ chạy khi bước trước thành công (`waitFor`):

1. **test**: trong `python:3.11-slim`, cài `requirements.txt` và `pytest`, chạy `pytest tests/`.
2. **build**: build image với 2 tag `gcr.io/$PROJECT_ID/ai-agent:$COMMIT_SHA` và `:latest`, dùng `--cache-from` bản `latest` để tận dụng layer cache.
3. **push**: đẩy cả 2 tag lên Container Registry.
4. **deploy**: `gcloud run deploy` image theo đúng commit SHA lên region `asia-southeast1`: public, 1–10 instance (min 1 để tránh cold start), 512Mi / 1 CPU, timeout 60 s, `ENVIRONMENT=production`, `OPENAI_API_KEY` lấy từ Secret Manager.

`service.yaml` mô tả cùng service đó dưới dạng Knative: mỗi instance nhận tối đa 80 request đồng thời (`containerConcurrency: 80`), liveness probe `/health`, startup probe `/ready`, `AGENT_API_KEY` cũng lấy từ secret. Đọc kỹ thì thư mục này không có `tests/`, `Dockerfile` hay `requirements.txt`, nên chạy nguyên trạng thì bước test sẽ fail và pipeline dừng ngay ở bước 1. Pipeline phải được đặt ở gốc repo của app thật.

## Part 4: API Security

### Exercise 4.1–4.3: Test results

**4.1 — API key** (`04-api-gateway/develop`, chạy với `AGENT_API_KEY=secret-key-123 python app.py`)

- Key được kiểm ở dependency `verify_api_key` (đọc header `X-API-Key` bằng `APIKeyHeader`), gắn vào `/ask` bằng `Depends(verify_api_key)`.
- Thiếu key thì 401, **sai key thì 403** (code mẫu tách 2 mã; ở Part 6 hợp đồng yêu cầu cả 2 trường hợp đều 401 nên em trả 401).
- Rotate key: key đọc từ biến môi trường lúc khởi động, nên rotate = đặt giá trị mới trên platform rồi restart/redeploy. Muốn không gián đoạn thì cho app chấp nhận 2 key (cũ và mới) trong lúc client chuyển, xong mới bỏ key cũ.
- Thêm một anti-pattern: lúc khởi động app in nguyên key ra log (`API Key: secret-key-123`).

```text
$ curl -i -X POST http://localhost:8000/ask -H 'Content-Type: application/json' -d '{"question": "Hello"}'
HTTP/1.1 401 Unauthorized
{"detail":"Missing API key. Include header: X-API-Key: <your-key>"}

$ curl -i -X POST http://localhost:8000/ask -H 'X-API-Key: wrong-key' -H 'Content-Type: application/json' -d '{"question": "Hello"}'
HTTP/1.1 403 Forbidden
{"detail":"Invalid API key."}

$ curl -i -X POST http://localhost:8000/ask -H 'X-API-Key: secret-key-123' -H 'Content-Type: application/json' -d '{"question": "Hello"}'
HTTP/1.1 200 OK
{"question":"Hello","answer":"Tôi là AI agent được deploy lên cloud. Câu hỏi của bạn đã được nhận."}
```

**4.2 — JWT** (`04-api-gateway/production`): `POST /auth/token` nhận username/password, server ký JWT bằng HS256 với `JWT_SECRET`, payload gồm `sub`, `role`, `iat`, `exp` (60 phút). Client gửi `Authorization: Bearer <token>`; `verify_token` kiểm chữ ký và hạn rồi lấy `username`, `role` ra luôn, không cần tra database. Token hết hạn thì 401, token sai thì 403.

```text
$ curl -X POST http://localhost:8000/auth/token -H 'Content-Type: application/json' -d '{"username": "student", "password": "demo123"}'
{"access_token":"<TOKEN-đã-che>","token_type":"bearer","expires_in_minutes":60,"hint":"Include in header: Authorization: Bearer <20-ký-tự-đầu-đã-che>..."}

$ curl -i -X POST http://localhost:8000/ask -H 'Content-Type: application/json' -d '{"question": "Explain JWT"}'   # không có token
HTTP/1.1 401 Unauthorized
www-authenticate: Bearer
{"detail":"Authentication required. Include: Authorization: Bearer <token>"}

$ curl -i -X POST http://localhost:8000/ask -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' -d '{"question": "Explain JWT"}'
HTTP/1.1 200 OK
x-content-type-options: nosniff
x-frame-options: DENY
{"question":"Explain JWT","answer":"Tôi là AI agent được deploy lên cloud. Câu hỏi của bạn đã được nhận.","usage":{"requests_remaining":9,"budget_remaining_usd":1.9e-05}}
```

**4.3 — Rate limiting**

- Thuật toán: **sliding window** (sliding log), mỗi user một `deque` timestamp. Mỗi lần gọi bỏ các timestamp cũ hơn 60 s, đủ `max_requests` thì 429 kèm `Retry-After` tính từ request cũ nhất.
- Giới hạn: **10 request/phút** cho user thường (`student`), **100 request/phút** cho admin (`teacher`).
- "Bypass" cho admin: `ask_agent` chọn limiter theo role (`rate_limiter_admin if role == "admin" else rate_limiter_user`), nên admin có giới hạn cao hơn chứ không bị bỏ hẳn.
- Bộ đếm nằm trong RAM của process: chạy nhiều instance thì mỗi instance đếm riêng, giới hạn thực tế bị nhân lên. Vì vậy ở Part 6 em lưu window trong Redis.

```text
$ for i in {1..20}; do curl -s -o /dev/null -w "%{http_code} " -X POST http://localhost:8000/ask -H "Authorization: Bearer $TOKEN" ...; done
200 200 200 200 200 200 200 200 200 429 429 429 429 429 429 429 429 429 429 429

$ curl -i ... (request thứ 22, vẫn trong cửa sổ 60 s)
HTTP/1.1 429 Too Many Requests
x-ratelimit-limit: 10
x-ratelimit-remaining: 0
x-ratelimit-reset: 1795682861
retry-after: 59
{"detail":{"error":"Rate limit exceeded","limit":10,"window_seconds":60,"retry_after_seconds":59}}
```

(9 lần 200 trong vòng lặp, cộng 1 lần gọi ở 4.2, là đúng 10 request/phút.)

### Exercise 4.4: Cost guard implementation

Code mẫu (`04-api-gateway/production/cost_guard.py`) giữ chi phí trong RAM: mỗi user $1/ngày (vượt thì 402), tổng cả hệ thống $10/ngày (vượt thì 503). Vì nằm trong RAM nên restart là mất, nhiều instance thì mỗi instance đếm riêng. Thêm một lỗi nhỏ: response trả `"budget_remaining_usd": 1.9e-05` nhưng giá trị thực ra là số tiền **đã dùng** (`usage.total_cost_usd`), không phải số còn lại.

Ở Part 6 em làm cost guard trong Redis (`06-lab-complete/app/cost_guard.py`):

- Ngân sách tính cho cả service, theo ngày **và** tháng (UTC): key `cost:day:YYYY-MM-DD`, `cost:month:YYYY-MM`. Sang ngày/tháng mới là sang key mới (tự reset), key cũ tự hết hạn nhờ `EXPIRE` (2 ngày / 32 ngày).
- `check_budget()` gọi **trước** LLM: 1 lệnh `MGET` đọc cả 2 tổng; tổng nào ≥ `DAILY_BUDGET_USD` hoặc `MONTHLY_BUDGET_USD` thì 402 (kèm số đã dùng và ngân sách).
- `record_cost()` gọi **sau** LLM: cost = token vào × $0.00015/1K + token ra × $0.0006/1K, cộng vào 2 key bằng `INCRBYFLOAT` trong 1 pipeline. `INCRBYFLOAT` là lệnh nguyên tử nên 2 worker cộng cùng lúc không mất số (không đọc–cộng–ghi ở Python).
- Redis lỗi thì `/ask` trả 503, không gọi LLM khi không kiểm được ngân sách (fail closed).
- Kiểm: với ngân sách 0,00004 USD, sau khi đã dùng 3,375e-5, request tiếp theo vẫn 200 (đẩy tổng lên 4,5e-5), request sau đó trả `402 {"error":"Budget exceeded","daily_used_usd":4.5e-05,"daily_budget_usd":4e-05,...}`. Script chấm (ngân sách 0,000001) báo `402 ở request thứ 1`.

## Part 5: Scaling & Reliability

### Exercise 5.1–5.5: Implementation notes

**5.1 — Health checks.** `/health` là liveness: process còn sống là 200; bản develop kèm thêm phần trăm RAM (psutil). `/ready` là readiness: chỉ trả 200 khi sẵn sàng nhận traffic, đang khởi động hoặc đang tắt thì 503. Khác nhau ở hệ quả: liveness fail thì platform **restart** container, readiness fail thì load balancer **ngừng gửi traffic** nhưng không restart. Vì vậy ở Part 6, `/health` không chạm Redis (Redis chết thì restart agent cũng vô ích), còn `/ready` PING Redis và trả 503 khi Redis mất.

```text
$ curl http://localhost:8000/health
{"status":"ok","uptime_seconds":0.5,"version":"1.0.0","environment":"development","timestamp":"2026-11-26T08:45:23.564609+00:00","checks":{"memory":{"status":"ok","used_percent":36.7}}}
$ curl http://localhost:8000/ready
{"ready":true,"in_flight_requests":1}
```

(`in_flight_requests` là 1 vì middleware đếm luôn chính request `/ready` đang chạy.)

**5.2 — Graceful shutdown.** Em gửi `POST /ask?question=Long task` rồi `kill -TERM` sau 50 ms:

```text
{"answer":"Tôi là AI agent được deploy lên cloud. Câu hỏi của bạn đã được nhận."}
[HTTP 200] (request đang chạy lúc SIGTERM)
process thoát sau SIGTERM: 3.23 s; còn sống? no

INFO:     Shutting down
INFO:     127.0.0.1:40496 - "POST /ask?question=Long%20task HTTP/1.1" 200 OK
INFO:     Waiting for application shutdown.
2026-11-26 15:45:26,699 INFO 🔄 Graceful shutdown initiated...
2026-11-26 15:45:26,699 INFO ✅ Shutdown complete
INFO:     Finished server process [17696]
2026-11-26 15:45:26,699 INFO Received signal 15 — uvicorn will handle graceful shutdown
```

Request đang chạy vẫn hoàn thành với 200: uvicorn ngừng nhận kết nối mới ("Shutting down") nhưng chờ request cũ xong mới chạy phần shutdown của `lifespan`. Handler `handle_sigterm` tự đăng ký thì chạy **sau cùng**, sau cả "Finished server process", nên việc tắt êm là do uvicorn làm. Ở Part 6, `docker stop` agent của em thoát với exit code 0 sau 1,0 s.

**5.3 — Stateless design.** State trong RAM (dict `conversation_history`) chỉ đúng khi có một instance; scale ra nhiều instance thì request sau của cùng user có thể rơi vào instance khác không có history. `05-scaling-reliability/production/app.py` lưu session và history trong Redis (`session:<id>`, TTL 3600 s) nên instance nào cũng đọc được. Một điểm cần để ý: app này tự **lặng lẽ chuyển sang dict trong RAM** khi lúc khởi động không kết nối được Redis, tức là mất tính stateless mà không báo lỗi. Ở Part 6 em làm ngược lại: rate limit và cost guard luôn dùng Redis; Redis lỗi thì `/ready` 503 và `/ask` 503, không âm thầm đổi sang RAM.

**5.4 — Load balancing.**

```text
$ docker compose -p k5-day14-scaling up -d --build --scale agent=3
k5-day14-scaling-agent-1   Up 5 seconds (healthy)            8000/tcp
k5-day14-scaling-agent-2   Up 5 seconds (health: starting)   8000/tcp
k5-day14-scaling-agent-3   Up 5 seconds (health: starting)   8000/tcp
k5-day14-scaling-nginx-1   Up 5 seconds                      0.0.0.0:8080->80/tcp
k5-day14-scaling-redis-1   Up 16 seconds (healthy)           6379/tcp
```

Nginx khai `server agent:8000`; DNS của Docker trả về IP của cả 3 container `agent`, nên Nginx chia request kiểu round-robin. Đếm trong `docker compose logs agent`, 5 request `/chat` của test rơi vào agent-1: 1, agent-2: 2, agent-3: 2.

**5.5 — Test stateless.**

```text
$ python test_stateless.py
Session ID: 28a75fcf-00f2-4711-8939-73c328a75e3b
Request 1: [instance-00dd61]   Q: What is Docker?
Request 2: [instance-b9c96b]   Q: Why do we need containers?
Request 3: [instance-011acb]   Q: What is Kubernetes?
Request 4: [instance-00dd61]   Q: How does load balancing work?
Request 5: [instance-b9c96b]   Q: What is Redis used for?
Instances used: {'instance-011acb', 'instance-00dd61', 'instance-b9c96b'}
✅ All requests served despite different instances!
--- Conversation History ---
Total messages: 10
✅ Session history preserved across all instances via Redis!
```

5 request của cùng một session đi qua cả 3 instance, history vẫn đủ 10 message vì nằm trong Redis. Script không tự tắt instance nào, nên em thử thêm: `docker stop k5-day14-scaling-agent-2` rồi gửi tiếp 4 request cùng session:

```text
served_by= instance-00dd61 turn= 7 storage= redis [HTTP 200]
served_by= instance-011acb turn= 8 storage= redis [HTTP 200]
served_by= instance-00dd61 turn= 9 storage= redis [HTTP 200]
served_by= instance-011acb turn= 10 storage= redis [HTTP 200]
history count: 18
```

Cả 4 request đều 200, được 2 instance còn lại phục vụ (Nginx có `proxy_next_upstream error timeout http_503`), history lên 18 message. Cũng thấy một lỗi nhỏ của code mẫu: `turn` đếm dư 1 (sau 5 lượt, request thứ 6 báo `turn=7`) vì câu hỏi hiện tại đã được ghi vào history trước khi đếm.

## Part 6: Final Project — `check_production_ready.py`

Chạy bản đầy đủ (có Docker) kèm URL đã deploy, trong `06-lab-complete/`:

```text
$ python check_production_ready.py --public-url https://agent-production-4411633f.up.railway.app
...
     ✅ Docker: build image thành công — 4s
     ✅ Docker: image < 500 MB — 238 MB
     ✅ Docker: container chạy được, GET /health → 200
     ✅ Docker: `docker stop` tắt êm (exit code 0, < 10s) — exit code 0, 1.0s
     ✅ Public URL: GET https://agent-production-4411633f.up.railway.app/health → 200
...
  📋 Checklist Deliverable
     ✅ Dockerfile (multi-stage, < 500 MB)
     ✅ docker-compose.yml (agent + redis)
     ✅ .dockerignore
     ✅ Health check endpoint (GET /health)
     ✅ Readiness endpoint (GET /ready)
     ✅ API Key authentication
     ✅ Rate limiting
     ✅ Cost guard
     ✅ Config từ environment variables
     ✅ Structured logging
     ✅ Graceful shutdown
     ✅ Public URL ready (Railway / Render config)
----------------------------------------------------------------
  Result: 12/12 tiêu chí đạt · 44/44 checks passed
  🎉 PASS 12/12 — PRODUCTION READY! Deploy nào!
```

(Lần chạy đầu tiên build image mất 52 s; lần này 4 s vì dùng lại cache.)

## AI log

Em dùng **Claude Code** (model Claude Opus 5.5, chạy trong VS Code) suốt bài lab:

1. **Đọc repo và lên kế hoạch:** nhờ AI đọc toàn bộ đề (README, RULES, CHECKPOINTS, RUBRIC, script chấm) để liệt kê chính xác script `check_production_ready.py` kiểm những gì, rồi lên kế hoạch theo thứ tự điểm.
2. **Code Part 6:** AI viết các file trong `06-lab-complete/app/`, `Dockerfile`, `docker-compose.yml`, `.dockerignore`, `.env.example`, `railway.toml`, `render.yaml` theo thiết kế AI đề xuất và em duyệt (rate limit bằng Lua script nguyên tử trên Redis, cost guard bằng `INCRBYFLOAT`, ASGI middleware log JSON, `/ask` là `def` vì mock LLM dùng `time.sleep`). Kiểm bằng script chấm (`--static-only`, `--skip-docker`, rồi bản đầy đủ) và bằng curl cho từng nhánh 401/422/429/402/503.
3. **Chạy Part 1–5, Part 7 và deploy:** AI chạy các lệnh, gom output thật vào bài, tra tài liệu Railway/Render để viết đúng cú pháp.
4. **Những chỗ AI làm sai và cách phát hiện:**
   - Lần đầu tắt server bằng `kill` theo process group bị trượt (PGID khác `$!`), nên lần gọi Part 1 production đầu tiên rơi vào app develop cũ còn chạy. Phát hiện vì output không khớp code, chạy lại sau khi tắt đúng process.
   - AI giải thích lý do RPS tụt ở concurrency 100 bằng giả định "httpx chỉ giữ 20 kết nối keep-alive". Kiểm lại bằng code (`httpx.Limits(max_connections=100)` có `max_keepalive_connections=None`) thì sai, nên em bỏ giải thích đó, chỉ giữ phần đã đo (CPU của client, latency phía server, bộ đếm TCP của kernel).
   - Lệnh Locust `docker compose run --rm locust ...` trong CHECKPOINTS tự bật lại agent theo `deploy.replicas: 2`, nên lần đo "1 instance" đầu tiên thực ra có 2 instance. Phát hiện nhờ `docker stats` và panel req/s theo instance, đo lại với `--no-deps`.
   - Dockerfile của stack Part 7 thiếu `PYTHONUSERBASE`, nên container báo `No module named 'uvicorn'`. Sửa đúng một dòng (giống Dockerfile Part 5 và lưu ý ở CODE_LAB Step 8).
5. **Phần em tự làm và tự kiểm tra:**
   - Em tự quyết các lựa chọn chính: deploy lên Railway thay vì Render.
   - Những bước cần quyền của em thì em tự chạy: thêm user vào group `docker` (`sudo usermod -aG docker $USER`), đăng nhập Railway (`railway login`), commit và push.
   - Em tự chụp 4 ảnh phần deploy (`dashboard.png`, `running.png`, `test.png`, `variables.png`) và kiểm trong ảnh không lộ API key: giá trị biến trên Railway đều bị che, lệnh test chỉ in mã HTTP. Ảnh `test.png` lần đầu chỉ có 4 mã HTTP mà không thấy lệnh nào ứng với mã nào, nên em chụp lại bản có nhãn cho từng lệnh.
   - Em tự chạy 4 lệnh kiểm tra CP6 trên URL public và nhận đúng `200 / 200 / 401 / 200`.
