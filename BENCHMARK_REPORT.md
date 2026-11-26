# Benchmark & Observability Report — Day 14

**Họ tên:** Đinh Phúc Diên
**Ngày chạy:** 26/11/2026
**Môi trường:** Ubuntu 24.04.5 LTS, AMD Ryzen 7 4800H (8 nhân / 16 luồng), 22 GiB RAM, Docker 29.10.0 + Compose v5.8.0. Phần develop chạy thẳng trên máy bằng Python 3.12.13 (conda env AI20k, đúng bản pin trong `requirements.txt`); stack production chạy trong Docker (image `python:3.11-slim`).

Số liệu mục 2 và 3 lấy từ các file JSON trong `reports/` (bản gốc ở `06-lab-complete/benchmark-observability/develop/reports/`), mục 5 từ CSV trong `benchmark-results/`.

---

## 1. SLO của agent

| SLI | SLO | Lý do chọn ngưỡng này |
|---|---|---|
| p95 latency `/ask` | < 500 ms | Mock LLM tự tốn khoảng 150–230 ms mỗi câu (120 ms nền + 0–60 ms jitter + 0,2 ms mỗi token, v2 thêm ~20 ms retrieval). Đo được p95 216–283 ms ở concurrency 1–50, nên 500 ms còn dư gần gấp đôi. Đặt theo p95 chứ không theo avg vì 3% request chậm thêm 1,5 s (mục 2.2) |
| Error rate `/ask` | < 2 % | Mock cố tình lỗi upstream 1%, nên 2% chừa 1 điểm % làm error budget; đo được 0,33–1,33% khi concurrency ≤ 50. Alert trên Prometheus đặt lỏng hơn (5% kéo dài 1 phút) để không báo động vì spike ngắn |
| Accuracy trên golden dataset | ≥ 85 % | Ngưỡng của job CI ở Exercise 7.3, kèm điều kiện không câu nào bị regression so với bản đã duyệt. Bản v2 em nộp đạt 100% (23/23) |

---

## 2. Benchmark hiệu năng (develop, `load_test.py`)

### 2.1 Concurrency vs latency (agent v2)

Mỗi mức 300 request: `python load_test.py --url http://localhost:8002 --requests 300 --concurrency <c> --out reports/load_v2_c<c>.json`.

| Concurrency | RPS | p50 (ms) | p95 (ms) | p99 (ms) | Error rate | SLO |
|---|---|---|---|---|---|---|
| 1 | 4.41 | 187.9 | 216.1 | 1689.6 | 1.33% | ✅ PASS |
| 10 | 35.71 | 190.4 | 222.4 | 1693.4 | 1.33% | ✅ PASS |
| 50 | 116.62 | 202.4 | 282.8 | 1703.7 | 1.33% | ✅ PASS |
| 100 | 55.44 | 556.3 | 3411.4 | 3704.6 | 2.67% | ❌ FAIL (cả p95 lẫn error rate) |

**Nhận xét:** RPS có tăng tuyến tính theo concurrency không? Vì sao?

Không tuyến tính. Từ 1 lên 10, RPS tăng 8,1 lần (4,41 → 35,71), gần đúng định luật Little: RPS ≈ concurrency ÷ latency trung bình (1 ÷ 0,2285 s ≈ 4,4 và 10 ÷ 0,2558 s ≈ 39). Từ 10 lên 50 chỉ tăng 3,3 lần, trong khi lý thuyết là 50 ÷ 0,2426 s ≈ 206 req/s. Lý do: với 300 request thì mỗi worker chỉ gửi 6 request, cả lần chạy chỉ dài 2,57 s, nên vài request chậm ~1,7 s rơi vào cuối là chiếm phần lớn thời gian chạy và kéo RPS xuống.

Ở 100, RPS còn tụt xuống 55,44 và p95 lên 3.411 ms. Em chạy thêm vài lần chẩn đoán (không ghi file) để tìm chỗ nghẽn:
- Latency phía server, đọc từ log JSON của agent cho đúng các request của bài đo, gần như không đổi: p95 219,6 ms ở c=50 so với 233,0 ms ở c=100.
- Kernel không bỏ kết nối nào: `TcpExtListenOverflows = 0`, `TcpExtTCPSynRetrans = 0`. Gọi bằng `localhost` hay `127.0.0.1` cũng cho kết quả như nhau.
- Process agent chỉ dùng 16–20% một core. Process `load_test.py` dùng 3,91 s CPU cho 300 request ở c=100, so với 1,09 s ở c=50 (gấp 3,6 lần, khoảng 71% một core).

Vậy agent chưa bão hoà; phần trễ thêm nằm ở chính công cụ sinh tải (Python + httpx, một process, chạy chung máy với agent). Em đoán đó là chi phí điều phối khi 100 coroutine cùng tranh pool kết nối của httpx, nhưng chưa đo được tới mức đó. Muốn đo đúng ở mức tải này phải chạy nhiều process sinh tải, hoặc dùng Locust phân tán trên máy khác.

### 2.2 Tail latency

Mỗi lần khởi động lại agent v2 với `MOCK_SLOW_RATE` tương ứng, rồi chạy `--requests 300 --concurrency 20` (file `reports/load_v2_slow_<rate>.json`).

| `MOCK_SLOW_RATE` | avg (ms) | p95 (ms) | p99 (ms) |
|---|---|---|---|
| 0 | 193.7 | 220.1 | 228.2 |
| 0.03 (mặc định) | 228.9 | 224.6 | 1694.9 |
| 0.1 | 376.2 | 1697.9 | 1717.0 |

**Nhận xét:** Chỉ số nào nhạy nhất với request chậm? Vì sao SLO không nên đặt theo average?

p99 nhạy nhất. Chỉ 3% request chậm đã kéo p99 từ 228,2 lên 1.694,9 ms (gấp 7,4 lần), trong khi avg chỉ tăng 35 ms (193,7 → 228,9) và p95 gần như đứng yên (220,1 → 224,6). Lên 0,1 thì hơn 5% request bị chậm nên p95 cũng nhảy lên 1.697,9 ms và vi phạm SLO 500 ms, còn avg mới tăng 182,5 ms so với lúc không có request chậm. Nếu đặt SLO theo avg (vd < 400 ms) thì cả 3 cấu hình đều "đạt", dù ở mức 0,1 cứ 10 người dùng là có 1 người phải chờ khoảng 1,7 s. Percentile đo đúng trải nghiệm của nhóm người dùng bị chậm nhất, còn avg trộn nhóm đó vào số đông nên che mất. Vì vậy SLO đặt theo p95/p99.

---

## 3. Benchmark chất lượng (develop, `eval/run_eval.py`)

| Chỉ số | Agent v1 | Agent v2 | Agent v2 (sau khi sửa KB) |
|---|---|---|---|
| Accuracy | 4.3% (1/23) | 91.3% (21/23) | 100.0% (23/23) |
| Avg tokens / câu | 56.2 | 109.1 | 118.1 |
| Tổng cost (USD) | 0.000392 | 0.000762 | 0.000829 |
| Cost / câu đúng (USD) | 0.00039195 | 0.00003627 | 0.00003603 |
| Quality gate | FAIL (ngưỡng 80%) | PASS (ngưỡng 80%, 0 regression so với v1) | PASS (ngưỡng 100%, 0 regression so với v2) |

File: `reports/eval_v1.json`, `reports/eval_v2.json` (chạy với `--baseline reports/eval_v1.json`), `reports/eval_v2_fixed.json` (chạy với `--min-accuracy 1.0 --baseline reports/eval_v2.json`).

**Những câu v2 trả lời sai ban đầu và cách bạn sửa:**

| ID | Keyword bị thiếu | Bạn đã sửa gì |
|---|---|---|
| scaling-03 | `cpu`, `memory`, `custom metrics` | Thêm vào `KNOWLEDGE_BASE` một tài liệu với từ khoá `hpa`, `kubernetes`, `autoscal`, nói HPA tăng/giảm số pod theo CPU, memory hoặc custom metrics (RPS, độ dài hàng đợi) |
| security-02 | `token`, `hết hạn`, `chữ ký` | Thêm một tài liệu với từ khoá `jwt`, so sánh JWT (token có chữ ký số, chứa thời điểm hết hạn, server kiểm chữ ký không cần tra database) với API key (chuỗi bí mật cố định, không tự hết hạn) |

Trước khi chạy lại eval, em viết một script nhỏ so tài liệu mà `retrieve_context()` trả về cho 38 câu (23 câu golden cùng các câu trong `load_test.py` và `locustfile.py`) giữa bản gốc và bản đã sửa. Chỉ đúng 2 câu trên đổi tài liệu (câu HPA của Locust là cùng câu `scaling-03`), nên không câu nào khác bị ảnh hưởng. Kết quả `eval_v2_fixed.json`: 23/23, 0 regression. Phần KB đã sửa cũng được chép sang `production/utils/mock_llm.py` để stack Docker dùng cùng dữ liệu.

**Nhận xét về trade-off chất lượng / chi phí / latency giữa v1 và v2:**

v2 thêm bước retrieval nên prompt dài hơn: 109,1 token mỗi câu so với 56,2 (gấp 1,94 lần), tổng cost 0,000762 so với 0,000392 USD, p95 trong lần eval 207,7 so với 185,6 ms (thêm 22,1 ms do bước tìm tài liệu ~20 ms và prompt dài hơn). Đổi lại, accuracy tăng từ 4,3% lên 91,3%, nên chi phí cho mỗi câu trả lời đúng giảm từ 0,00039195 xuống 0,00003627 USD, tức rẻ hơn 10,8 lần. Sau khi sửa KB, token trung bình tăng thêm 9 (lên 118,1) vì 2 câu kia giờ cũng có context, nhưng cost cho mỗi câu đúng gần như không đổi (0,00003603). Vì vậy khi so 2 phiên bản em nhìn cost / câu đúng, không nhìn cost / câu: bản rẻ hơn trên mỗi request (v1) thực ra đắt hơn gấp 10 lần trên mỗi câu trả lời dùng được.

**Quality gate trong CI:** file `.github/workflows/eval.yml` chạy cho mỗi pull request đụng tới `develop/`. Job bật agent v2 (`MOCK_ERROR_RATE=0` để gate chỉ đo chất lượng), rồi chạy `run_eval.py --min-accuracy 0.85 --baseline reports/eval_v2_fixed.json`. `run_eval.py` trả exit code 1 khi accuracy dưới ngưỡng hoặc có câu từng đúng ở baseline mà giờ sai. Em thử chạy agent v1 với `--baseline reports/eval_v2.json`: accuracy 4,3%, 20 câu regression, **exit code 1**. Trong GitHub Actions, exit code khác 0 làm step fail và job fail; bật "Require status checks to pass" trong branch protection thì PR không merge được. Lưu ý: repo này là fork nên GitHub Actions có thể đang tắt cho tới khi bật ở tab Actions.

---

## 4. Observability stack (production)

Stack bật bằng `docker compose -p k5-day14-observability up -d --build` (2 agent + Nginx + Prometheus + Grafana + Jaeger + Locust). Tải nền là Locust headless 30 user (`-u 30 -r 5`), chạy bằng `docker compose run -d --no-deps ...` thay cho việc bấm Start trên web UI.

Trước khi chạy được, em phải sửa 1 dòng trong `production/Dockerfile`: image cài thư viện bằng `pip install --user` rồi copy sang `/home/agent/.local`, nhưng user `agent` được tạo với home là `/app` (`useradd -d /app`), nên Python tìm package ở `/app/.local` và container restart liên tục với lỗi `ModuleNotFoundError: No module named 'uvicorn'`. Em thêm `ENV PYTHONUSERBASE=/home/agent/.local`, giống Dockerfile của Part 5 và lưu ý ở CODE_LAB Step 8.

### 4.1 Screenshot

- [x] Dashboard Grafana khi đang có tải (thấy rõ Golden Signals): [grafana-dashboard.png](screenshots/grafana-dashboard.png), chụp 16:26:57 lúc đang có tải nền 30 user, 2 instance
- [x] Một trace chậm trong Jaeger (thấy span nào chiếm thời gian): [jaeger-slow-trace.png](screenshots/jaeger-slow-trace.png)
- [x] Một trace lỗi trong Jaeger (có event `exception`): [jaeger-error-trace.png](screenshots/jaeger-error-trace.png)
- [x] Trang Alerts của Prometheus với ít nhất 1 alert đang **firing**: [prometheus-alert-firing.png](screenshots/prometheus-alert-firing.png), chụp 16:30:09, thấy 3 alert cùng firing (`AgentHighErrorRate`, `AgentInstanceDown`, `LLMCostBurnRateHigh`)

**Trả lời Exercise 7.4** (đo bằng PromQL lúc 16:26:27, 30 user, 2 instance):

1. **p95 và avg:** p95 = 294 ms, avg = 236 ms, p50 = 179 ms, còn p99 = 1.833 ms. p95 chỉ cao hơn avg 58 ms vì chỉ 3% request bị mock làm chậm (dưới 5% thì p95 chưa "chạm" tới nhóm chậm), nhưng p99 lộ ra ngay nhóm đó. Avg cao hơn p50 là do chính 3% request chậm kéo lên: khoảng cách giữa các đường cho thấy có một đuôi latency mà avg không thể hiện được.
2. **Nginx có chia đều không:** có. `sum by (instance) (rate(http_requests_total{route="/ask"}[1m]))` cho 9,47 và 9,35 req/s cho 2 instance. Lúc chạy 3 instance cũng chia đều 18,57 / 18,20 / 18,50 req/s.
3. **Vì sao input tokens/s > output tokens/s:** 1.506,7 so với 817,0 token/s (gấp 1,84 lần). Prompt gửi vào LLM gồm system prompt, tài liệu retrieve được và câu hỏi, còn output chỉ là câu trả lời (ở mock là chính tài liệu đó), nên phần vào luôn dài hơn phần ra.
4. **`curl http://localhost:8080/metrics`** trả `404 Not Found` từ Nginx, do `location = /metrics { return 404; }`. Metrics lộ thông tin nội bộ (route, lưu lượng, version, chi phí) nên không public ra ngoài. Prometheus vẫn scrape được vì nó gọi thẳng `agent:8000/metrics` trong mạng Docker (DNS service discovery), không đi qua Nginx.

### 4.2 Thí nghiệm "phá hệ thống"

Thời gian đo bằng một script nhỏ poll `GET /api/v1/alerts` mỗi 2 giây và ghi mốc mỗi khi alert đổi trạng thái. Thời điểm đổi cấu hình (`T0`) được ghi ngay trước lệnh `docker compose up -d` (hoặc `docker pause`). Toàn bộ nhật ký nằm ở `benchmark-results/alerts_timeline.log` và `benchmark-results/experiment_markers.log`.

| # | Thay đổi | Alert nào firing | Thời gian từ lúc đổi → firing | Panel nào phản ánh rõ nhất |
|---|---|---|---|---|
| A | `MOCK_ERROR_RATE=0.2` | `AgentHighErrorRate` (critical) | 82 s (T0 16:27:21 → pending 16:27:43 → firing 16:28:43) | Error rate (giá trị lúc firing 19,6%), Requests/s theo status code (đường 503) |
| B | `MOCK_SLOW_RATE=0.3` | `AgentHighLatencyP95` (warning) | 141 s (T0 16:34:17 → pending 16:34:38 → firing 16:36:38) | Latency /ask p50/p95/p99: p95 1,91 s, p99 1,98 s, nhưng p50 vẫn 0,207 s và avg 0,607 s |
| C | `LLM_MODEL=mock-llm-large` | `LLMCostBurnRateHigh` (warning) | 167 s (T0 16:46:01 → pending 16:46:48 → firing 16:48:48), đo ở tải 10 user | Cost burn rate (USD/giờ): $0,85 → $12,18 (rate 1 phút); LLM latency p95 0,497 s |
| D | `docker pause` 1 instance (agent-1) | `AgentInstanceDown` (critical) | 42 s (T0 16:28:51 → pending 16:29:03 → firing 16:29:33) | Instances up: 2 → 1 |
| E | `AGENT_VERSION=v1` | Không có | — | Chỉ bảng "Phiên bản đang chạy" (đổi sang v1). Retrieval hit ratio **không** báo gì: panel vẫn hiện 100% trong mấy phút đầu ([ảnh](screenshots/extra-experiment-e-v1.png)) |

Cách đọc các mốc thời gian: thời gian tới firing = thời gian để biểu thức vượt ngưỡng (A: error rate trong cửa sổ 1 phút vượt 5% sau 22 s; D: một lần scrape bị timeout, 12 s) cộng đúng giá trị `for` của rule (A 1 phút, B và C 2 phút, D 30 giây).

Những điều em thấy khi chạy thật:
- **Cost alert đã firing từ trước khi thí nghiệm.** Ngay ở tải nền 30 user với model nhỏ, cost burn rate đo được là $2,33/giờ, vượt ngưỡng $2/giờ. Alert này firing từ lúc chạy benchmark 100 user, rồi chập chờn pending/inactive quanh ngưỡng ($2,00–2,03/giờ) và tự firing lại lúc 16:34:24 mà không có thay đổi nào. Vì vậy với thí nghiệm C em giảm tải nền xuống 10 user (cost $0,851/giờ, không còn alert nào) trước khi đổi model, để đo được thời gian thật. Ngưỡng $2/giờ quá sát mức chạy bình thường, đúng kiểu gây alert fatigue: nên đặt theo baseline đo được.
- **Model large đắt hơn 16,7 lần mỗi request**, nhưng chi phí theo giờ chỉ tăng ~14 lần. Cost mỗi request đo được: $0,000639 so với $0,0000383 (×16,7, đúng tỉ lệ bảng giá). Nhưng mỗi request chậm hơn (LLM p95 0,497 s so với ~0,2 s) nên mỗi user Locust gửi ít request hơn: 5,27 so với 6,12 request/s (×0,86), và 16,7 × 0,86 ≈ 14,3.
- **Mỗi lần tạo lại container** (`up -d` sau khi đổi `.env`), `AgentInstanceDown` lên `pending` 4–6 giây cho target cũ rồi tự hết, nhờ `for: 30s` nên không báo động giả. Với `docker pause` thì container vẫn còn trong DNS nhưng không trả lời scrape, nên `up == 0` kéo dài và alert firing.
- Em làm D cùng lúc với A (để có ≥ 2 alert firing trong một ảnh), nên không tách riêng được tác động của D lên panel Error rate, và em chưa đo số 504 phía Locust/Nginx. Theo cấu hình Nginx (`proxy_read_timeout 10s`; `proxy_next_upstream` không thử lại POST), request rơi vào instance bị pause sẽ thành 504 ở Nginx. Agent không bao giờ xử lý xong request đó nên metric của agent không đếm. Muốn thấy lỗi này phải giám sát thêm ở tầng Nginx hoặc đặt probe từ bên ngoài.

**Thí nghiệm E không làm alert nào firing. Bạn sẽ phát hiện loại sự cố này trong production bằng cách nào?**

Trong lúc chạy v1 (tải 10 user): error rate 0,6%, p95 199 ms, không alert nào. v1 vốn còn nhanh hơn v2 vì không có bước retrieval (lúc eval cùng điều kiện: p95 185,6 so với 207,7 ms). Nhưng câu trả lời đã sai. Panel Retrieval hit ratio cũng không cứu được: v1 không gọi retrieval nên counter `agent_retrieval_total` chỉ đứng yên, không có "miss" nào. Truy vấn với cửa sổ 1 phút trả về no data, còn panel dùng cửa sổ 5 phút vẫn vẽ 100% từ dữ liệu cũ của v2, sau đó mới thành trống. Một panel trống không làm ai giật mình, nên chỉ nhìn dashboard thì sự cố này gần như vô hình. Hỏi "Readiness probe fail thì chuyện gì xảy ra?" thì v1 trả câu chung chung "Đây là câu trả lời từ AI agent (mock)…". Metric hạ tầng chỉ đo nhanh hay chậm, sống hay chết, không đo đúng hay sai. Để bắt loại sự cố này em sẽ:
1. Chặn từ trước khi deploy bằng quality gate trong CI (`run_eval.py` với golden dataset, exit code 1 khi accuracy giảm hoặc có regression).
2. Chạy eval trên một tập câu hỏi canary định kỳ (vd 5 phút một lần) vào bản đang chạy, xuất kết quả thành metric (vd `agent_eval_accuracy`) và alert khi dưới 85%.
3. Alert trên các tín hiệu chất lượng sẵn có: retrieval hit ratio của v2 (bình thường ~100%) tụt hoặc mất dữ liệu, `agent_info` báo version khác version đã duyệt.
4. Thu phản hồi người dùng (thích/không thích) và chấm mẫu một phần traffic bằng LLM-as-judge.

### 4.3 Debug bằng trace

Em lấy trace qua API của Jaeger (`/api/v3/traces`, vì bản Jaeger 2.23 không còn `/api/traces` cũ), sắp theo thời gian giảm dần. Trace dài nhất rơi vào lúc chạy benchmark 100 user với 1 instance:

- `trace_id`: `590b273febe404014319d51da0fe5adf`
- Tổng thời gian: 1.940,2 ms (span `POST /ask`)
- Span chiếm nhiều thời gian nhất: `chat mock-llm-small` (1.641,1 ms, 84,6%). Các span còn lại: `agent.run` 1.734,3 ms, `agent.retrieve_context` 92,9 ms (4,8%). Khoảng 206 ms còn lại nằm ngoài `agent.run` (middleware, kiểm API key, parse body, chờ event loop). Trace này rơi vào lúc 1 instance bị giới hạn 0,5 CPU phải nhận 100 user (16:17:28), nên phần chờ này lớn hơn hẳn lúc tải nhẹ.
- Dòng log tương ứng (grep theo `trace_id`):

```json
{"ts": "2026-11-26T09:17:30.347929+00:00", "level": "INFO", "service": "observable-agent", "instance": "ac7be104e04e", "event": "llm_call", "trace_id": "590b273febe404014319d51da0fe5adf", "span_id": "1a6ce2ff3e8aa041", "request_id": "19427c89fd0a", "model": "mock-llm-small", "agent_version": "v2", "input_tokens": 81, "output_tokens": 46, "cost_usd": 4e-05, "llm_ms": 1640.8}
{"ts": "2026-11-26T09:17:30.348259+00:00", "level": "INFO", "service": "observable-agent", "instance": "ac7be104e04e", "event": "http_request", "trace_id": "590b273febe404014319d51da0fe5adf", "span_id": "1a6ce2ff3e8aa041", "request_id": "19427c89fd0a", "method": "POST", "route": "/ask", "status": 200, "ms": 1939.7}
```

Kết luận: request chậm vì LLM (mock) chậm, không phải vì code của agent. `llm_ms` trong log (1.640,8) khớp với span LLM, `ms` của request (1.939,7) khớp với span gốc.

Trace lỗi (`619aafc1c7a56862d6ba891ce0e1cbce`): `POST /ask` trả 503 sau 114 ms. Span `chat mock-llm-small` có status ERROR, `error.type = upstream_unavailable` và event `exception` với `exception.type = utils.mock_llm.LLMError`, `exception.message = Upstream LLM error: 503 Service Unavailable (mock)`. Dòng log tương ứng:

```json
{"ts": "2026-11-26T09:24:43.689044+00:00", "level": "INFO", "service": "observable-agent", "instance": "d501debbd4b5", "event": "llm_error", "trace_id": "619aafc1c7a56862d6ba891ce0e1cbce", "span_id": "4239cfe0b4937ba6", "request_id": "9d6f3e78a24b", "error": "Upstream LLM error: 503 Service Unavailable (mock)"}
```

---

## 5. Benchmark scaling (production, Locust headless, 100 users, 2 phút)

Số liệu lấy từ dòng `/ask` trong `benchmark-results/scale_1_stats.csv` và `scale_3_stats.csv` (dòng `Aggregated` có cả `/health`: 64,46 và 65,57 req/s; p95 430 và 250 ms).

| Số instance | RPS | p50 (ms) | p95 (ms) | p99 (ms) | Failures |
|---|---|---|---|---|---|
| 1 | 58.71 | 200 | 460 | 1700 | 64 / 7001 (0,91%) |
| 3 | 59.57 | 200 | 260 | 1700 | 64 / 7103 (0,90%) |

Lưu ý cách chạy: lệnh trong CHECKPOINTS là `docker compose run --rm locust ...`. Lần đầu em chạy y như vậy sau `up --scale agent=1` thì `docker stats` lại thấy **2 agent**. `run` tự khởi động các service mà locust phụ thuộc (locust → nginx → agent) theo `deploy.replicas: 2`, tức là lần đo "1 instance" đó thực ra có 2 instance (panel "Requests/s theo instance" trên Grafana cũng thấy 2 đường ở đợt tải đầu). Em bỏ kết quả đó, đưa về 1 agent rồi chạy lại với `--no-deps` (`docker compose -p k5-day14-observability run --no-deps --rm locust ...`), kiểm Prometheus chỉ còn đúng 1 target `agent`. Lần 3 instance cũng chạy với `--no-deps` sau `up -d --scale agent=3` (3 target `up`).

**Giải thích kết quả:** Scale có cải thiện p95 không? Nút thắt nằm ở đâu?

Có. p95 của `/ask` giảm từ 460 xuống 260 ms. RPS gần như không đổi (58,71 → 59,57), còn p99 giữ nguyên 1.700 ms. Ba con số này có ba lý do khác nhau:

- **RPS không tăng vì tải bị giới hạn bởi chính kịch bản Locust.** Mỗi user nghỉ 0,5–2 s (trung bình 1,25 s) giữa các request, nên 100 user chỉ tạo khoảng 100 ÷ (1,25 + ~0,25) ≈ 66 req/s, khớp với 64,5–65,6 req/s của dòng Aggregated. Agent chưa phải nút thắt về thông lượng, thêm instance thì không có thêm request để phục vụ.
- **p95 giảm vì hết xếp hàng.** Với 1 instance (giới hạn 0,5 CPU), agent dùng 24–37% CPU, số request đang xử lý lên tới 24, p95 HTTP theo Prometheus là 437 ms trong khi p95 của riêng LLM chỉ 198 ms: khoảng 240 ms chênh lệch là thời gian chờ và xử lý trong một container bị giới hạn CPU. Với 3 instance, mỗi instance chỉ nhận ~18,5 req/s, phần lớn thời gian dùng 9–15% CPU (vài mẫu `docker stats` vọt lên 24–28%), p95 HTTP còn 296 ms, gần sát latency của LLM.
- **p99 không đổi vì đó là đuôi latency của LLM.** Mock cho 3% request chậm thêm 1,5 s ngay trong lời gọi LLM, thêm bao nhiêu instance agent cũng không làm LLM nhanh hơn (p95 của LLM giữ ~198 ms ở cả hai lần chạy). Vậy nút thắt còn lại là LLM upstream. Muốn cải thiện đuôi phải xử lý ở tầng LLM (timeout + retry/hedging, cache, model nhanh hơn), không phải scale agent.

---

## 6. Kết luận

- 3 điều bạn học được về benchmark & observability:
  1. **Phải kiểm cả công cụ đo, không chỉ đọc số.** Hai lần em suýt rút kết luận sai: ở concurrency 100, nút thắt là process `load_test.py` chứ không phải agent; ở bài scaling, lệnh `docker compose run` âm thầm bật lại 2 agent. Cả hai lần đều phát hiện nhờ đối chiếu với số phía server (log JSON, Prometheus, `docker stats`) và kiểm số instance thật.
  2. **Percentile nói thật hơn trung bình, và scale ngang không chữa được đuôi latency của upstream.** 3% request chậm làm p99 tăng 7,4 lần trong khi avg chỉ tăng 35 ms. Thêm instance chỉ xoá phần xếp hàng (p95 460 → 260 ms), còn p99 vẫn 1.700 ms vì nằm ở LLM.
  3. **Observability hạ tầng không thấy lỗi chất lượng, và alert cũng cần được kiểm chứng như code.** Đổi sang v1 làm câu trả lời sai mà không alert nào kêu, phải có eval/quality gate. Ngược lại, ngưỡng cost $2/giờ firing ngay ở tải bình thường (30 user = $2,33/giờ). Alert rules pass `promtool test rules` nhưng ngưỡng vẫn phải chỉnh theo baseline đo thật.
- Nếu đưa agent này lên production thật, bạn sẽ thêm metric / alert nào nữa?

  - **Chất lượng:** chạy eval trên tập canary định kỳ và xuất `agent_eval_accuracy`, alert khi < 85%; alert khi retrieval hit ratio của v2 < 80% trong 10 phút, **hoặc khi counter retrieval ngừng tăng** (`sum(rate(agent_retrieval_total[5m])) == 0` trong khi vẫn có traffic; thí nghiệm E cho thấy v1 làm metric này đứng yên chứ không tụt), hoặc khi `agent_info` báo version khác version đã duyệt.
  - **Tầng ngoài agent:** metric 5xx/504 của Nginx (lỗi của thí nghiệm D không nằm trong metric của agent) và một probe từ bên ngoài (blackbox exporter) gọi `/ask` thật.
  - **Cost:** đặt ngưỡng theo baseline đo được (vd > 2 lần baseline tuần trước) thay vì $2/giờ cố định; thêm alert khi chi phí trong ngày đạt 80% `DAILY_BUDGET_USD` (trước khi cost guard ở Part 6 bắt đầu trả 402).
  - **Saturation:** CPU throttling của container (1 instance 0,5 CPU đã phải xếp hàng ở 100 user) và số request đang xử lý theo từng instance, để scale trước khi p95 tăng.
  - **SLO:** đổi alert error rate/latency cố định sang alert theo tốc độ đốt error budget (multi-window burn rate), để vừa bắt sự cố nhanh vừa không báo vì spike ngắn.

---

## Phụ lục — Exercise 7.1 và câu hỏi thảo luận

**Exercise 7.1**

1. Ví dụ mỗi loại metric trong `/metrics` của v2 sau 1 request:
   - Counter: `http_requests_total{method="POST",route="/ask",status="200"} 1.0`, `llm_tokens_total{model="mock-llm-small",type="input"} 91.0`, `llm_cost_usd_total{model="mock-llm-small"} 4.665e-05`
   - Gauge: `agent_in_flight_requests 0.0`, `agent_info{model="mock-llm-small",version="v2"} 1.0`
   - Histogram: `http_request_duration_seconds_bucket{le="0.2",method="POST",route="/ask"} 0.0`, kèm `_count 1.0` và `_sum 0.2043` (request này mất 204 ms nên không rơi vào bucket ≤ 0,2 s)
2. Nếu label `route` dùng URL thật (`request.url.path`), mỗi URL lạ mà bot quét (`/wp-admin`, `/.env`, `/a1b2c3`…) tạo ra một bộ time series mới cho `http_requests_total` (nhân với method và status) và cho histogram (nhân thêm 12 bucket). Số series tăng không giới hạn, Prometheus tốn RAM, scrape và query chậm dần. Dùng `route.path` (template) thì mọi URL không khớp route đều gom về `unmatched`.
3. Nhiệm vụ: em thêm Histogram `agent_question_length_chars` (bucket 20/50/100/200/500/1000/2000 ký tự) vào `develop/app.py`, gọi `observe(len(body.question))` trong `/ask`. Sau 1 câu hỏi 40 ký tự: `agent_question_length_chars_count 1.0`, `_sum 40.0`. Dùng histogram chứ không dùng label vì độ dài có vô số giá trị.

**Câu hỏi thảo luận**

1. *Dashboard xanh nhưng trả lời sai:* observability hạ tầng không phát hiện được (thí nghiệm E chứng minh). Cần thêm giám sát chất lượng: eval golden dataset trong CI và chạy định kỳ trên bản đang chạy, chấm mẫu bằng LLM-as-judge, phản hồi người dùng, metric như retrieval hit ratio.
2. *Vì sao Prometheus pull:* Prometheus tự quyết nhịp scrape, biết ngay target nào không trả lời (`up == 0`, như thí nghiệm D), app không cần biết địa chỉ hệ thống giám sát. Với Cloud Run scale về 0, instance sống ngắn và không có địa chỉ cố định, nên pull dễ bỏ sót. Khi đó hợp hơn là push (OTLP/remote write) hoặc dùng monitoring có sẵn của nền tảng.
3. *Label `user_id` với 100.000 user:* mỗi metric nhân lên 100.000 series (histogram còn nhân thêm số bucket), hàng triệu series làm Prometheus hết RAM và query rất chậm. Thông tin theo user nên để trong log/trace (có `trace_id`), không để trong label metric.
4. *Trace mọi request:* tốn CPU/bộ nhớ để tạo và gửi span, tốn băng thông và chỗ lưu ở Jaeger. Sampling 10% giảm chi phí nhưng dễ mất đúng những trace hiếm cần xem (chậm, lỗi). Cách thường dùng là tail-based sampling: giữ hết trace lỗi/chậm, chỉ lấy mẫu trace bình thường.
5. *`for: 0s` hay `for: 30m`:* `for: 0s` báo động với mọi spike ngắn. Ở lab, mỗi lần tạo lại container `AgentInstanceDown` lên pending 4–6 s; với `for: 0s` thì lần deploy nào cũng thành một alert, gây alert fatigue. `for: 30m` thì phát hiện quá chậm: người dùng chịu lỗi nửa tiếng và error budget cháy hết trước khi có alert.
