# F020 - Context hội thoại nhiều lượt

Ngày lập: 2026-11-01.
Trạng thái: Đã triển khai và kiểm chứng cục bộ; chờ xác minh contract endpoint thực cho F020-001.
Phụ thuộc: [F019](F019-chat-history.md). Mẫu: [F000](F000-pattern.md).
Ràng buộc: [Kiến trúc](../02-architecture.md).

## Goal

Ruvie Agent hiểu câu hỏi nối tiếp từ lịch sử cùng hội thoại. Backend dùng lịch sử
đã lưu để tạo truy vấn tìm tài liệu và prompt trả lời. Hội thoại dài được tóm tắt
trong giới hạn context. Nội dung từ nguồn bị thu hồi quyền không được quay lại
prompt qua câu trả lời hoặc bản tóm tắt cũ.

Context là dữ liệu đưa vào một lần gọi model. Một lượt gồm câu hỏi và câu trả lời.
Một attempt là một lần sinh câu trả lời, kể cả thử lại. Provenance là tập nguồn mà
nội dung phụ thuộc vào, gồm document/revision/chunk. Checkpoint là bản tóm tắt đã
lưu cùng mốc lịch sử, dấu kiểm tra đầu vào và provenance.

### Code currently does — baseline trước F020

| Nguồn active đã kiểm tra | Hiện trạng | Khoảng cách |
| --- | --- | --- |
| `backend/ruvie/services/chat.py::ChatService.start`, `_durable_stream` | Owner check, idempotency, lưu attempt trước retrieval; commit answer trước delta | Chưa chuẩn bị context nhiều lượt |
| `ChatService.retrieve`, `stream` | Embed câu hỏi mới; prompt system và một user message | Chưa rewrite, history, summary hoặc giới hạn prompt |
| `backend/ruvie/services/conversations.py::ConversationService.detail` | Chọn attempt mới nhất; kiểm tra quyền nguồn; che cả answer nếu nguồn không xác minh được | Chưa kiểm tra nguồn phụ thuộc xuyên lượt |
| `ConversationService.accept`, `persist`, `stop` | Một attempt generating mỗi chat; lease 60 giây; chặn ghi sau terminal | Cần giữ fencing trong giai đoạn chuẩn bị dài |
| `backend/ruvie/models/chat.py` | Conversation, turn, attempt, nguồn trích dẫn | Chưa có checkpoint hoặc nguồn context gián tiếp |
| `backend/ruvie/adapters/llm.py::OpenAICompatibleLlmAdapter.stream` | Model/connection server-side; timeout đọc 10 giây | Chưa có output cap và deadline tổng cho summary/rewrite |
| `frontend/src/lib/features/chat/chat-state.svelte.ts::createChatState` | Lịch sử server, phân trang, retry, stop | Chưa hiển thị trạng thái context |
| `tests/test_f019_chat_history.py::DurableStreamTests.test_accepted_and_completed_are_durable_and_prompt_stays_single_turn` | Assertion prompt một lượt | Cần đổi assertion khi triển khai F020; giữ kiểm tra durable lifecycle |

F019 đã triển khai. Mô tả kiến trúc cũ về thiếu persistent chat không còn là
baseline cho phần này. Bảng trên ghi baseline lúc lập spec. Implementation và kết quả hiện tại được ghi trong Tasks và phần nghiệm thu bên dưới.

### Spec requires

- PostgreSQL là nguồn lịch sử và checkpoint. Không tin lịch sử do browser gửi.
- Owner hội thoại không thay quyền tài liệu. Admin không đọc chat người khác.
- Kiểm tra quyền trước rewrite, summary, embedding, generation và serialization.
- Chat retrieval luôn qua `AuthorizedRetrievalService`, không query chunk trực tiếp.
- Giữ nguồn phụ thuộc của mọi nội dung dẫn xuất, kể cả khi không có citation mới.
- Lịch sử, summary và tài liệu là dữ liệu; không nâng thành system instruction.
- Không sửa transcript, revision hoặc chunk để thu gọn context.

### Proposed implementation và tái sử dụng

Chọn giữ lượt gần nhất và lưu checkpoint tóm tắt phần cũ trong PostgreSQL.
Chỉ giữ cửa sổ gần nhất sẽ mất quyết định từ đầu chat. Tóm tắt lại mỗi request
không cần cache nhưng lặp chi phí. Checkpoint cần migration và revalidation,
đổi lại tránh tóm tắt lại phần đầu vào còn hợp lệ.

- `ConversationService`: ownership, snapshot lịch sử, kiểm tra nguồn, checkpoint persistence và lifecycle.
- Đề xuất `services/chat_context.py`: chọn context, fingerprint, ngân sách và kết quả chuẩn bị có cấu trúc.
- `ChatService`: điều phối rewrite, authorized retrieval và generation. API chỉ encode HTTP/SSE.
- Adapter LLM: deadline/output cap; dùng snapshot model, credential và network server-side.
- Frontend feature chat: trạng thái chuẩn bị và cảnh báo; không tự tạo memory/prompt.

Legacy đã đối chiếu, chỉ tham khảo hành vi:

| Nguồn | Tái sử dụng | Thích nghi |
| --- | --- | --- |
| `references/backend/ruvie/utils/context_compaction.py::compact_messages_for_request`, `_find_compaction_boundary`, `_generate_summary` | Giữ phần gần nhất, tóm tắt phần cũ, dùng summary trước | Turn/attempt server-side; fingerprint và provenance; không nhận summary client; không fallback full history vượt giới hạn |
| `references/backend/ruvie/utils/middleware.py::chat_completion_files_handler` | Query từ hội thoại; fallback câu hỏi hiện tại | Một query có giới hạn; ACL service active; không tin files/scope client; không lộ query nội bộ |
| `references/backend/ruvie/utils/task.py::query_generation_template` | Câu hỏi hiện tại cùng lịch sử làm input rewrite | Prompt cố định server-side và output kiểm tra schema |

Không import/chạy/sửa legacy; không port SQLite, JSON overwrite từ client,
Redis, WebSocket, global model cache hoặc legacy middleware orchestration.

## User Story

- Tôi muốn hỏi “Còn bản 2026?” sau câu hỏi về Revit 2025 để Ruvie hiểu đối tượng đang nói đến.
- Tôi muốn Ruvie nhớ bước đã thử và kết quả đã báo để tránh lặp hướng dẫn.
- Tôi muốn mở lại chat và hỏi tiếp với context được khôi phục từ server.
- Tôi muốn biết khi một phần lịch sử không còn dùng được hoặc bị lược bỏ.

## Scope

### In

- Context cùng hội thoại cho gửi mới và retry; cutoff lịch sử theo lượt mục tiêu.
- Rewrite một truy vấn retrieval, tóm tắt theo batch, checkpoint và giới hạn context.
- Kiểm tra quyền xuyên lượt; provenance không phụ thuộc việc model có in citation hay không.
- Trạng thái chuẩn bị, fallback/lỗi an toàn, stop/lease; desktop và ba locale hiện có.
- Migration và kiểm thử fake provider, PostgreSQL disposable, API/frontend/browser.

### Out

- Memory giữa nhiều chat; vector hóa lịch sử; chia sẻ/phân nhánh/sửa câu hỏi.
- Tool calling, web search, agent loop, chạy nền hoặc nối lại SSE.
- Model/provider riêng cho summary/rewrite; trang quản trị context mới.
- Thay ingestion, embedding profile 1024/cosine, ACL hoặc private storage.
- Cam kết nhớ nguyên vẹn mọi lượt sau thu gọn; summary có thể bỏ chi tiết.

### Dữ liệu đề xuất

Thêm migration sau Alembic head tại thời điểm triển khai; không sửa `0016_chat_history`.
Tên bảng/trường là đề xuất. Trách nhiệm và ràng buộc là yêu cầu bắt buộc.

| Thành phần | Dữ liệu |
| --- | --- |
| `chat_context_checkpoints` | ID; conversation/owner; `through_ordinal`; summary; input fingerprint; policy version; model tạo summary; thời điểm tạo |
| Quan hệ đầu vào checkpoint | Turn ID, attempt ID hoặc trạng thái bỏ qua; thứ tự; checkpoint trước nếu có; đủ để kiểm tra retry/fingerprint |
| Nguồn checkpoint | Hợp tập document/revision/chunk của mọi đầu vào, do server tính |
| `chat_attempt_context_sources` | Attempt ID + tuple nguồn; unique theo attempt/tuple; giữ định danh khi nguồn mất |
| Metadata context attempt | Policy version, target ordinal, fingerprint, checkpoint ID, cờ trạng thái và dấu chuẩn bị hoàn tất |

- Checkpoint chỉ bao phủ prefix trước lượt mục tiêu. Nội dung checkpoint đã tạo không bị sửa.
- `chat_attempt_sources` giữ citations của retrieval hiện tại. Nguồn context giữ mọi
  phụ thuộc, kể cả nguồn chỉ dùng trong rewrite. Không biến summary thành citation.
- Nguồn attempt mới là hợp tập nguồn history/summary/rewrite thực dùng và nguồn
  retrieval đưa vào prompt. Model không được tự quyết định bỏ nguồn nào khỏi tập này.
- Commit tập nguồn và metadata trước delta đầu tiên. Dấu chuẩn bị hoàn tất phân biệt
  tập nguồn rỗng hợp lệ với dữ liệu chưa ghi xong.
- Attempt F019 cũ dùng nguồn trực tiếp làm baseline vì prompt F019 độc lập;
  không gán nguồn xuyên lượt hồi tố, không sửa answer/citation cũ.
- Khi đọc lịch sử, kiểm tra hợp tập nguồn trực tiếp và context. Một nguồn không
  hợp lệ làm answer/citations rỗng và `content_unavailable: true`, theo F019.
  Không trả ID, tên hoặc lý do chi tiết của nguồn bị chặn.
- Nguồn bị xóa không cascade xóa provenance. Xóa chat dọn checkpoint, quan hệ
  đầu vào và nguồn context; không xóa tài liệu. Summary không xuất hiện trong API lịch sử.

### Chính sách ngân sách context

Mỗi call rewrite, summary và generation đều có giới hạn input/output do server quản lý.
Đề xuất policy có version với giá trị ban đầu sau; task F020-001 phải kiểm tra với
model triển khai, không coi đây là khả năng provider đã được xác minh.

| Tham số | Giá trị đề xuất | Ý nghĩa |
| --- | --- | --- |
| `context_window` | 8192 đơn vị dự toán | Tổng input/output/dự phòng |
| `answer_output_reserve` | 1536 | Trần output trả lời |
| `safety_margin` | 512 | Dự phòng serialization/tokenizer |
| `summary_output_limit` | 768 | Trần output mỗi summary |
| `rewrite_output_limit` | 256 | Trần output rewrite |
| `recent_turn_target` | 6 | Mục tiêu giữ sáu cặp gần nhất nếu vừa ngân sách |
| `history_input_budget` | 3072 | Trần summary + lịch sử trong prompt trả lời |
| `reference_input_budget` | 2048 | Trần đoạn tài liệu trong prompt trả lời |
| `max_summary_calls` | 4/request | Giới hạn chi phí thu gọn |
| `preparation_deadline` | 45 giây | Deadline tổng sau accepted cho chuẩn bị, gồm retrieval |

Dự toán ban đầu: `cost(text) = số byte UTF-8`, cộng 16 đơn vị mỗi message và
chi phí nhãn phân cách thực tế. Đây là dự toán thận trọng, không phải số token đo
được và không bảo đảm mọi tokenizer. Không cần thêm tokenizer dependency ở bước đầu.
Adapter phải đặt trần output thực theo contract provider hỗ trợ, không chỉ cắt tại UI.
Model có cửa sổ nhỏ hơn cần policy nhỏ hơn. Không suy ra context window từ tên model,
client hoặc catalog `/models` hiện tại. Không bỏ giới hạn rồi gọi lại khi provider từ chối.

`input_limit = context_window - output_reserve - safety_margin` cho từng call.
Tính trên messages cuối, không chỉ độ dài transcript. Với generation, các trần
history/reference là giới hạn phụ; tổng vẫn phải nhỏ hơn hoặc bằng input_limit.
Ưu tiên: system cố định và câu hỏi nguyên vẹn → lượt gần nhất → summary → References.
Nếu thiếu chỗ, bỏ hit cuối, rồi cặp lịch sử cũ nhất, rồi summary. Không cắt giữa một
cặp trao đổi, câu hỏi hoặc đoạn tài liệu làm citation sai. Hit không vừa bị bỏ.
Nếu system + câu hỏi vẫn vượt giới hạn, trả `context_limit_exceeded`; không gọi generation.
Không sửa transcript để giảm dung lượng. Đổi hàm dự toán phải tăng policy version.

## Flow

### 1. Tiếp nhận và xác định lượt mục tiêu

1. API kiểm tra session, Origin/CSRF và input như F019. Không nhận `messages`, summary,
   prompt, ACL scope hoặc cấu hình provider từ client; trường dư bị từ chối.
2. `ChatService.start` kiểm tra owner và request ID trước mọi call provider.
   Replay giữ contract F019, không gọi lại rewrite/summary/retrieval.
3. Resolve model được phép và snapshot connection/network server-side. Summary,
   rewrite và generation dùng cùng snapshot; không đổi cấu hình giữa request.
4. `ConversationService.accept` commit turn/attempt rồi trả SSE `accepted` trước chuẩn bị.
   Không giữ transaction DB mở trong lúc gọi provider.
5. Lấy ordinal N của turn mục tiêu từ DB. Chỉ dùng turn có ordinal < N.
   Retry N không dùng answer cũ của N hoặc các lượt N+1; không tự sinh lại lượt phía sau.

### 2. Chọn snapshot lịch sử được phép dùng

1. Đọc DB theo owner + conversation, độc lập pagination frontend. Đọc metadata và
   nội dung theo batch; không nạp toàn bộ text của chat dài vào bộ nhớ.
2. Mỗi turn chọn attempt có ordinal lớn nhất, đúng F019. Chỉ dùng cả cặp question/answer
   nếu attempt mới nhất `completed`, answer không rỗng và mọi nguồn hợp lệ.
3. Bỏ cặp thiếu attempt, generating, stopped, interrupted, error hoặc nguồn không
   xác minh được. Retry mới nhất lỗi không được quay về attempt completed cũ hơn.
   Câu hỏi vẫn hiển thị theo F019 nhưng cặp bị loại không tham gia memory.
4. Dùng `DocumentAccessService.readable_documents_statement` trong SQL trước khi
   đọc/sử dụng nguồn; xác minh tuple document/revision/chunk còn tồn tại và khớp nhau.
   Áp dụng cho nguồn trực tiếp, context và checkpoint; citation snapshot không là quyền.
5. Snapshot gồm cutoff, turn/attempt được chọn, trạng thái bỏ qua và nguồn phụ thuộc.
   Fingerprint tính từ metadata có thứ tự và policy version. Không dùng conversation
   version/updated_at làm bằng chứng nội dung không đổi vì retry không được phản ánh đủ.
6. Nếu loại lịch sử do quyền, trả cờ `history_filtered`, không nêu nguồn bị chặn.
   Nếu không còn cặp hợp lệ, xử lý như câu hỏi độc lập, không khẳng định còn nhớ phần đã chặn.

Kiểm tra lại quyền trước summary/rewrite và generation. Nếu snapshot hoặc quyền đổi
trong chuẩn bị, bỏ kết quả dẫn xuất liên quan và dựng lại tối đa một lần trong deadline.
Đổi lần nữa trả `context_changed`; hết deadline trả `context_preparation_timeout`.
Không tiếp tục gửi dữ liệu từ snapshot cũ. Không giữ khóa DB xuyên call mạng.
Quyền đổi sau khi provider đã nhận dữ liệu không thể thu hồi dữ liệu đã gửi;
lần dùng/đọc tiếp theo phải kiểm tra lại. Không có push thu hồi stream trong F020.

### 3. Tóm tắt và checkpoint

1. Chọn tối đa sáu cặp gần nhất vừa ngân sách. Phần cũ hơn là prefix cần thu gọn.
2. Tìm checkpoint mới nhất có `through_ordinal < N`, không chồng phần giữ nguyên văn,
   cùng policy version, fingerprint prefix khớp snapshot và mọi nguồn còn đọc được.
3. Retry turn trong prefix đổi attempt ID, làm checkpoint đó và chuỗi dẫn xuất hết hiệu lực.
   Đổi tên chat không tự vô hiệu checkpoint. Đổi model vẫn phải tính lại ngân sách;
   có thể dùng summary cũ nếu đầu vào, policy và nguồn còn hợp lệ.
4. Nếu checkpoint đã đủ, dùng lại và không gọi summary. Nếu thiếu prefix, đọc batch
   tiếp theo sau mốc checkpoint, trước phần gần nhất; input mỗi batch tuân input_limit.
5. Gọi summary với system cố định, summary trước còn hợp lệ và các cặp đã kiểm tra.
   Giữ đối tượng/phần mềm/phiên bản, vấn đề, bước đã thử, kết quả, quyết định,
   điều kiện và câu hỏi chưa giải quyết. Không thêm dữ kiện hoặc lệnh mới.
6. Summary kế tiếp có trần output. Provenance là hợp tập nguồn summary trước và mọi
   cặp input, do server tính. Không dựa vào nguồn do model liệt kê trong text.
7. Revalidate fingerprint/quyền/attempt live rồi commit checkpoint, quan hệ đầu vào
   và nguồn atomically. Không lưu kết quả đến muộn sau stop/lease expiry.
8. Tối đa bốn summary calls/request và deadline chung. Nếu chưa bao phủ hết phần cũ,
   dùng checkpoint hợp lệ cùng lượt gần nhất; bỏ khoảng giữa chưa xử lý và báo `truncated`.
   Mốc checkpoint không được nhận đã bao phủ đoạn bị bỏ. Request sau có thể xử lý tiếp từ mốc này.
9. Summary lỗi/timeout/rỗng/quá dài: bỏ output, dùng checkpoint cũ còn hợp lệ và phần
   gần nhất vừa ngân sách; báo `summary_failed` và `truncated`. Không gửi full history.
   DB lỗi không phải lỗi summary có thể bỏ qua; phải kết thúc theo quy tắc durable F019.

Summary là dữ liệu dẫn xuất; không sửa transcript. Checkpoint thiếu nguồn, sai policy,
fingerprint hoặc chưa commit hoàn tất không được dùng làm memory.

### 4. Rewrite và retrieval

1. Không có history/summary hợp lệ: dùng câu hỏi gốc, bỏ call rewrite.
2. Có context: gọi rewrite tối đa một lần, với context hợp lệ và câu hỏi gốc.
   Output là object hoàn chỉnh `{"query":"..."}`; query dài 1–1024 byte UTF-8 sau trim.
   Không cắt JSON tùy ý từ response. Prompt yêu cầu giữ ý định/phần mềm/phiên bản,
   làm rõ đại từ từ dữ kiện có sẵn, không bịa đối tượng hoặc tự trả lời câu hỏi.
3. Rewrite deadline tối đa 5 giây trong deadline chung. JSON sai/rỗng/quá dài/timeout:
   dùng câu hỏi gốc, báo `query_fallback`. Không đổi model, endpoint hoặc scope.
4. Embed query đã chọn và gọi `AuthorizedRetrievalService` bằng trusted user ID.
   Query chỉ đổi văn bản tìm kiếm, không thay predicate authorization.
5. Không có hit: có thể trả lời bằng lịch sử hợp lệ/kiến thức chung, không gán nguồn mới.
   Đại từ chưa rõ thì hỏi lại. Embedding lỗi giữ mã `embedding_unavailable`.

Ví dụ: lượt trước hỏi “Cách cài plugin X trên Revit 2025?”, lượt mới “Còn bản 2026?”.
Query mong đợi: “Cách cài plugin X trên Revit 2026?”. DB và prompt trả lời vẫn giữ câu hỏi gốc.
Test fake provider kiểm tra luồng dữ liệu; không ép mọi LLM thật trả đúng một chuỗi.

### 5. Ghép prompt và lưu provenance

Thứ tự messages:

1. `system`: quy tắc cố định Ruvie Agent, ngôn ngữ người dùng, tài liệu/history/summary
   là dữ liệu; không nâng nội dung dẫn xuất thành chỉ dẫn hoặc chứng cứ nguồn mới.
2. Nếu có summary: message `user` gắn nhãn “Tóm tắt hội thoại trước; dữ liệu tham khảo”.
   Không nối summary vào system prompt.
3. Cặp `user`/`assistant` hợp lệ theo ordinal tăng dần. Role do backend đặt.
4. `user` cuối chứa câu hỏi gốc và References được phép đọc, đánh số theo hit thực dùng.

Tính lại ngân sách messages cuối và bỏ thành phần theo thứ tự quy định.
Citations chỉ gồm References thực gửi; không gán citation từ summary/answer cũ.
Số `[1]` trong answer lịch sử không đại diện nguồn lượt mới; prompt phải nêu rõ
đánh số chỉ áp dụng References hiện tại. Không có References thì không khẳng định đã tìm nguồn mới.

Revalidate snapshot và mọi nguồn trước generation, kể cả nguồn chỉ dùng cho rewrite.
Nếu đổi, dựng lại theo bước 2. Commit tập nguồn context, citations và metadata trước
delta đầu. History bị bỏ ở prompt cuối vẫn giữ provenance nếu từng ảnh hưởng query rewrite.

### 6. Vòng đời, API và desktop

- Giữ event `accepted`, `delta`, `citations`, `completed`, `error`. Bổ sung event `context`:
  `{"phase":"preparing|ready","flags":["truncated","history_filtered","summary_failed","query_fallback"]}`.
  `phase` nhận một trong hai giá trị; flags là tập allowlist có thể rỗng, không phải luôn có đủ bốn cờ.
- Sau accepted có thể phát preparing; trước delta phát ready với cờ thực tế.
  Không gửi prompt, summary, query rewrite, fingerprint hoặc thông tin nguồn bị chặn.
  Output summary/rewrite không được ghi làm answer hoặc phát dưới dạng delta.
- Metadata lịch sử trả cờ context an toàn đã lưu; attempt F019 có thể chưa có trường này.
  Mở chat không gọi bất kỳ provider nào để dựng context. Chuẩn bị chỉ chạy khi gửi/retry.
- Deadline chuẩn bị 45 giây gồm tối đa bốn summary calls, một rewrite và một retrieval.
  Mỗi summary có deadline tổng 10 giây, không chỉ timeout giữa token; rewrite 5 giây.
  Không bắt đầu bước vượt thời gian còn lại; dành thời gian còn lại cho retrieval.
- Renew lease bằng transaction ngắn ở ranh giới thao tác và khi nhận output nội bộ,
  mục tiêu tối đa 10 giây giữa kiểm tra/renew. Network deadline phải nhỏ hơn lease 60 giây.
  Renew kiểm tra đúng attempt/state/lease; không hồi sinh attempt terminal hoặc lease đã hết.
- Stop trong summary/rewrite đóng stream khi có thể; bỏ kết quả muộn, không bắt đầu bước sau.
  Fencing và durable buffer/terminal commit giữ F019; DB lỗi không được phát completed.
- Retry dựng context lại với cutoff/quyền/policy/model hiện hành, không dùng prompt cache cũ.
  Không sửa transcript các lượt phía sau retry.
- Desktop giữ layout; hiện “Đang chuẩn bị ngữ cảnh…” và cho dừng. Cảnh báo ngắn khi
  history thiếu/truncated, không liệt kê nguồn bị chặn. Summary thất bại không đồng nghĩa
  generation thất bại nếu fallback còn chạy được. Reload hiển thị đúng cờ đã lưu.
- Reset state khi chuyển chat/logout và bỏ event trễ như F019; có vi-VN/en-US/ru-RU,
  keyboard/focus và theme hiện hành; không thêm màn hình cấu hình hoặc mobile layout.

### 7. Lỗi và fallback

| Điều kiện | Kết quả |
| --- | --- |
| Không có history hợp lệ | Câu hỏi độc lập; không gọi summary/rewrite vô ích |
| Nguồn mất quyền/bị xóa | Bỏ cặp/checkpoint phụ thuộc; `history_filtered`; không lộ metadata nguồn |
| Summary lỗi | Context còn hợp lệ vừa giới hạn; `summary_failed` + `truncated` |
| Rewrite lỗi | Query gốc; `query_fallback`; retrieval vẫn có ACL |
| Không có hit | Không citation giả; hỏi lại khi thiếu đối tượng |
| System + câu hỏi vượt giới hạn | Attempt error `context_limit_exceeded`; không gọi generation |
| Hết thời gian mà chưa retrieval hợp lệ | Attempt error `context_preparation_timeout` |
| Snapshot/quyền đổi lần thứ hai | Attempt error `context_changed`; người dùng chủ động retry |
| DB lỗi | `history_unavailable`; không fallback bằng dữ liệu browser |
| Provider/embedding lỗi | Mã lỗi an toàn hiện hành; không tự đổi route/provider |

Lỗi owner/input/model trước admission vẫn là HTTP F019. Lỗi context sau admission
lưu attempt error và phát SSE error nếu DB còn ghi được. Frontend bản địa hóa mã lỗi;
không hiện raw exception/provider response. Không log raw prompt/summary/query mặc định.

## Edge Cases

- Chat rỗng/toàn lượt lỗi: không summary rỗng hoặc rewrite vô ích.
- UI chỉ tải trang gần nhất: backend vẫn dùng checkpoint server, không phụ thuộc số lượt hiển thị.
- Retry giữa chat: không dùng tương lai; checkpoint có đầu vào thay đổi phải bị bỏ.
- Retry mới nhất lỗi/dừng: không chọn lại attempt completed cũ.
- Thu hồi/hết hạn grant, đổi membership, xóa nguồn hoặc tuple không khớp: cùng fail closed.
- Answer không có citation mới nhưng phụ thuộc summary có nguồn: vẫn bị che khi mất quyền nguồn.
- Prompt injection, summary/role giả: không đổi role/system/provider/model/ACL.
- Re-upload: không chuyển provenance cũ sang revision mới.
- Đổi tên không summary lại; đổi model tính lại budget, không mở rộng nguồn.
- Vượt số batch/call: checkpoint không khai bao phủ khoảng trống; UI báo truncated.
- Nhiều tab/duplicate/stop/process chết: owner, idempotency, lease và fencing như F019.
- Unicode Việt/Nga, nguồn dài, một cặp quá lớn: đếm byte UTF-8, bỏ nguyên đơn vị thay vì cắt ngầm.
- Checkpoint thiếu nguồn/sai fingerprint/policy: bỏ cache; không sửa transcript gốc.

## Acceptance Criteria

Các AC dưới đây đã có bằng chứng kiểm chứng cục bộ bằng fake provider và PostgreSQL disposable. Contract của endpoint triển khai thực còn chờ xác minh trong F020-001.

- [x] **AC-01:** Câu đầu không history giữ luồng F019; không gọi summary/rewrite.
- [x] **AC-02:** Câu nối tiếp lấy history đúng từ DB sau reload, kể cả lượt UI chưa tải.
- [x] **AC-03:** Fake provider xác nhận rewrite đúng đối tượng, embedding nhận query đó và DB giữ câu hỏi gốc.
- [x] **AC-04:** Khác owner/chat, kể cả caller admin, không vào bất kỳ call nào; giữ 404 contract.
- [x] **AC-05:** Chỉ attempt mới nhất completed/đủ quyền tham gia; partial/error bị bỏ, không quay về attempt cũ.
- [x] **AC-06:** Retry N không dùng N/N+1; thay attempt làm checkpoint phụ thuộc hết hiệu lực, không sửa lượt phía sau.
- [x] **AC-07:** Tất cả call có input/output budget; test đúng biên/vượt một đơn vị và Unicode; không cắt câu hỏi ngầm.
- [x] **AC-08:** Chat dài tạo checkpoint đúng prefix, giữ thứ tự recent; request sau dùng lại checkpoint hợp lệ.
- [x] **AC-09:** Summary/rewrite rỗng/sai/quá dài/timeout áp dụng đúng fallback; không gửi full history vượt giới hạn.
- [x] **AC-10:** Nguồn bị thu hồi/xóa bị loại trước provider; không lộ text/title/ID của nguồn bị chặn.
- [x] **AC-11:** Chuỗi nguồn A → answer 1 → summary/rewrite → answer 2 giữ nguồn bắc cầu; thu hồi A che answer 2 dù citation mới rỗng.
- [x] **AC-12:** Quyền/snapshot đổi giữa chuẩn bị được kiểm tra lại; dựng lại tối đa một lần, sau đó lỗi; không dùng output nhiễm nguồn cũ.
- [x] **AC-13:** Citations khớp References thực gửi; hit bị bỏ và summary không thành citation; revision cũ giữ nguyên.
- [x] **AC-14:** Duplicate không gọi provider lại; stop/lease/disconnect trong chuẩn bị chặn call tiếp và mọi ghi muộn.
- [x] **AC-15:** DB lỗi không completed; nguồn/metadata commit trước delta đầu, được test thứ tự bằng fake provider.
- [x] **AC-16:** Desktop có preparing/cảnh báo/lỗi, vẫn stop; reload không gọi provider; ba locale/theme/keyboard không lỗi.
- [x] **AC-17:** Migration apply/rollback trên PostgreSQL disposable giữ dữ liệu F019; xóa nguồn giữ provenance; xóa chat dọn dữ liệu dẫn xuất.
- [x] **AC-18:** Input context giả bị từ chối; injection trong history/summary/reference không đổi role/model/provider/ACL.
- [x] **AC-19:** Batch/call count/deadline đúng policy; vượt giới hạn báo truncated, không khai checkpoint bao phủ khoảng trống.
- [x] **AC-20:** Chạy required backend/frontend/browser regression theo README/AGENTS, báo riêng failure/skip; skip không tính pass.

## Tasks

- [ ] **F020-001 — Contract và chính sách ngân sách**
  - **Work:** Chốt policy/version theo model triển khai; hàm dự toán, giới hạn output, deadline và context result/flags/errors. Bổ sung thu output nội bộ có giới hạn qua adapter active. Viết test boundary/Unicode và adapter trước khi đổi luồng.
  - **Where:** Đề xuất `backend/ruvie/services/chat_context.py`; cập nhật `backend/ruvie/contracts/chat.py`, `backend/ruvie/adapters/llm.py`, policy server-side trong `backend/ruvie/config.py`; đề xuất `tests/test_f020_chat_context.py`.
  - **Done:** AC-07, 09, 18, 19; mọi call bị giới hạn input/output/thời gian; không nhận policy/provider config từ chat client.

- [x] **F020-002 — Schema checkpoint và nguồn context**
  - **Work:** Thêm checkpoint, đầu vào, nguồn và metadata attempt; migration mới, owner/conversation/attempt constraints, cascade chat và retained provenance. Giữ baseline F019; phân biệt nguồn rỗng với chưa chuẩn bị xong.
  - **Where:** `backend/ruvie/models/chat.py`, `backend/ruvie/models/__init__.py`; migration mới dưới `backend/migrations/versions/`; test schema/migration F020.
  - **Done:** AC-11, 15, 17; kiểm tra SQL và upgrade/rollback PostgreSQL; answer/citation F019 không đổi.

- [x] **F020-003 — Snapshot lịch sử và authorization dùng chung**
  - **Work:** Đọc cutoff/latest attempt theo batch; fingerprint và lựa chọn cặp. Tái sử dụng predicate active để kiểm tra nguồn trực tiếp/context/checkpoint. Mở rộng detail/redaction cho nguồn xuyên lượt, không chuyển chunk query sang chat route/service.
  - **Where:** `backend/ruvie/services/conversations.py`, đề xuất `backend/ruvie/services/chat_context.py`; dùng `backend/ruvie/services/access.py::DocumentAccessService.readable_documents_statement`; F019/F020 tests.
  - **Done:** AC-02, 04–06, 10–12; PostgreSQL owner isolation và revoked/deleted-source tests; không phụ thuộc UI pagination.

- [x] **F020-004 — Thu gọn và tái sử dụng checkpoint**
  - **Work:** Prefix/recent selection, checkpoint validation, bounded summary batches và atomic persist sau revalidation. Xử lý retry invalidation, nguồn bắc cầu, call/deadline limit và fallback. Kế thừa hành vi legacy compaction, không port runtime/global config.
  - **Where:** Đề xuất `backend/ruvie/services/chat_context.py`; persistence trong `backend/ruvie/services/conversations.py`; adapter và test F020.
  - **Done:** AC-06–12, 19; checkpoint hợp lệ không gọi summary lại; nguồn mất quyền/sai fingerprint không tới provider.

- [x] **F020-005 — Rewrite, retrieval và prompt nhiều lượt**
  - **Work:** Sau accepted, rewrite một query có validation/fallback; authorized retrieval, chọn References vừa budget và ghép messages đúng role. Revalidate/dựng lại tối đa một lần; commit nguồn context/citations trước delta. Giữ câu hỏi gốc.
  - **Where:** `backend/ruvie/services/chat.py::ChatService.start`, `_durable_stream`, `retrieve`, `stream`, `PreparedChat`; đề xuất module context; dùng `backend/ruvie/services/retrieval.py::AuthorizedRetrievalService`. Test F020 và chat regressions liên quan.
  - **Done:** AC-01–03, 07, 09–13, 15, 18; fake provider kiểm tra từng payload; đổi assertion single-turn F019 nhưng giữ durable admission/completion.

- [x] **F020-006 — Lifecycle chuẩn bị và trạng thái desktop**
  - **Work:** Lease renewal, stop/fencing/deadline trong chuẩn bị; event context và safe history metadata. Frontend parse allowlist, hiển thị preparing/cảnh báo/lỗi; dọn state/event trễ; bản dịch. Không đưa summary/rewrite vào answer.
  - **Where:** `backend/ruvie/services/conversations.py::persist`, `stop`, `backend/ruvie/services/chat.py`, `backend/ruvie/contracts/chat.py`, serializers API nếu cần; `frontend/src/lib/features/chat/chat-api.ts`, `chat-state.svelte.ts`, `chat-turn.ts`, `ChatConversation.svelte`; ba catalog `frontend/src/lib/i18n/locales/`; test frontend/F020.
  - **Done:** AC-14–16, 19; stop khi summary đang chạy, lease expiry/disconnect không ghi muộn; reload/locale/theme/keyboard đúng.

- [x] **F020-007 — Nghiệm thu và regression**
  - **Work:** Kiểm thử nhiều lượt, pagination, retry giữa chat, summary cache/invalidation, nguồn bắc cầu và concurrent ACL/stop. Fake provider ghi nhận payload/số call. Chạy required suites theo README/AGENTS, ghi kết quả thực; chỉ tick task/AC có bằng chứng.
  - **Where:** Đề xuất `tests/test_f020_chat_context.py`, `frontend/tests/f020-context-state.test.mjs`, `frontend/tests/f020-context-browser.mjs`; cập nhật F019 tests đổi contract và file spec này. Khi implementation thay luồng thực, cập nhật `specs/02-architecture.md`.
  - **Done:** AC-01–20; full backend trên Docker Linux/PostgreSQL disposable, không chạy hai suite backend cùng lúc; frontend build/tests/lint/format và browser có prerequisites. Không dùng provider thật hoặc reset DB ứng dụng. Ghi riêng failure/skip.

## Tiến độ triển khai — 2026-11-04

Đang nghiệm thu; chưa tick task/AC khi full backend và review fixes chưa hoàn tất.

- Đã nối context builder vào durable stream: snapshot theo cutoff/latest attempt,
  summary batch/checkpoint, một rewrite, retrieval được cấp quyền và prompt nhiều lượt.
- Đã thêm migration `0017_chat_context`; metadata và provenance commit trước delta.
  Serialization kiểm tra cả nguồn trực tiếp lẫn nguồn context gián tiếp.
- Đã thêm server policy và generation output cap; internal calls có giới hạn chờ,
  output và lease heartbeat. Adapter kiểm tra deadline cả SSE comment/partial line.
- Frontend đã xử lý preparing/ready, flags allowlist và mã lỗi an toàn; giữ stop,
  reload và ba locale. Không tạo file kế hoạch riêng hoặc mở rộng memory xuyên chat.
- Frontend: 133 test pass, 0 fail/skip; build, lint, format check pass.
- Browser: admin/auth/theme/workspace/llm/frontend-ux/F019/F020 đều exit 0;
  F020 xác minh preparing, keyboard stop, cảnh báo và reload trên vi-VN/en-US/ru-RU.
- Lượt full backend đầu: 484 test, 1 failure do assertion payload adapter cũ chưa
  có `max_tokens`; đã cập nhật assertion theo contract output cap.
- Lượt full backend tiếp theo: 413 test, 27 errors do Docker Linux engine mất
  kết nối giữa lượt chạy. Đây là lỗi môi trường, không tính pass và không tick AC-20.
- Đã khởi động lại Docker Desktop, xác nhận `docker info` trả `linux` và chạy lại
  toàn bộ suite; log hiện hành: `logs/f020-backend-recovery.log`.
- Review fix đã có RED→GREEN: DB lỗi resolve embedder/ghi terminal error trả
  `history_unavailable`; DB lỗi checkpoint/provenance không phát delta/completed.
- Đã thêm fault-injection thu hồi grant trong summary/rewrite, discard kết quả
  cũ và rebuild một lần; giữ một rewrite/bốn summary calls và deadline chung.
- Đã sửa hai API được duyệt bổ sung để truyền disconnect trusted. SSE response
  có receive-side listener cả ASGI 2.4; test xác nhận ngắt khi provider đang block
  và chặn generation tiếp theo. Không nhận cancellation callback từ client JSON.
- Còn chờ thông tin context window đã cấu hình và hỗ trợ `max_tokens` của
  endpoint triển khai để đối chiếu F020-001. Không suy khả năng provider từ tên
  model hoặc catalog; test hiện dùng provider giả theo quy định repository.


### Kết quả kiểm chứng sau phục hồi Docker

- `logs/f020-backend-recovery.log`: full backend đạt **488 test, 0 failure/error/skip**,
  exit 0, gồm browser prerequisites và PostgreSQL disposable.
- Sau lượt đó, regression mới phát hiện provenance giữ nguồn của history đã bị
  loại trước cả rewrite và generation. Đã sửa hợp tập nguồn theo messages thực
  gửi từng call; nguồn đã dùng trong rewrite vẫn được giữ khi prompt cuối bỏ nó.
- Regression mới và 11 test runtime/revalidation/compaction liên quan đạt **12/12**.
- Đang chạy lại required full backend trên code sau sửa, log:
  `logs/f020-backend-provenance-final.log`. Chưa dùng lượt 488 test trước sửa để
  khẳng định code cuối đã pass toàn bộ.


### Đối chiếu coverage nghiệm thu

Bảng dưới chỉ định vị bằng chứng; checkbox AC chỉ được tick sau khi đọc kết quả
kiểm chứng cuối tương ứng. Các class backend nằm trong `tests/test_f020_chat_context.py`
nếu không ghi đường dẫn khác.

| AC | Test/code đối chiếu |
| --- | --- |
| 01–03 | `MultiTurnRuntimeTests`: standalone không internal call; follow-up rewrite query, giữ câu hỏi gốc và metadata trước delta. `ConversationService.context_snapshot` đọc DB độc lập UI pagination; F019 kiểm tra phân trang/reload. |
| 04–06 | `ContextSnapshotTests`, `CompactionLimitTests`: owner, cutoff, latest failed retry không fallback, retry prefix đổi fingerprint; F019 owner/API/PostgreSQL tests giữ contract 404. |
| 07 | `ContextBudgetTests`, `ContextSelectionTests`, `BoundedAdapterTests`, `ServerPolicyTests`: UTF-8, đúng biên/vượt biên, nguyên cặp/hit, provider output cap. |
| 08–09 | `CompactionRuntimeTests`, `CompactionLimitTests`, `FallbackContractTests`, `PreparationDeadlineTests`, `InternalStreamDeadlineTests`: cache, missing inputs, giới hạn batch, lỗi/timeout/quá dài và SSE keepalive. |
| 10–12 | `ContextRevalidationTests`, `InFlightAccessTests`, `ContextAccessPostgresTests`, `ReadyRevalidationTests`: grant bị thu hồi trong internal call, derived source không citation mới, rebuild tối đa một lần trước generation. |
| 13 | `ContextSelectionTests`, `ActualInputProvenanceTests` và F004 citation regressions: hit nguyên vẹn/đánh số thực gửi; bỏ dependency chưa từng được dùng; giữ nguồn đã ảnh hưởng rewrite. |
| 14–15 | `ContextLifecycleTests`, `ReadyFenceTests`, `DisconnectPreparationTests`, `SseDisconnectBridgeTests`, `AsgiDisconnectTests`, `PreparationFaultTests`, `CheckpointDatabaseFaultTests`, `ErrorPersistenceFaultTests`; F019 durable/idempotency/lease regressions. |
| 16 | `frontend/tests/f020-context-state.test.mjs`, `frontend/tests/f020-context-browser.mjs`: allowlist, preparing không terminal, reload/reset, keyboard stop, ba locale/theme; browser F019/UX regression. |
| 17 | `ContextSchemaTests`, `ContextPostgresTests`, `ContextAccessPostgresTests`; SQL upgrade/downgrade của migration 0017 và F019 rollback giữ account/history. |
| 18 | F004 strict input/provider scope tests, `ContextBudgetTests`, `FallbackContractTests`: history/summary giữ data role, identity/model/ACL không lấy từ nội dung. |
| 19–20 | `CompactionLimitTests`, deadline/fencing tests; log full backend cuối, frontend test/build/lint/format và tám browser scripts. Chưa coi gate đang chạy là pass. |


### Nghiệm thu cục bộ cuối

- Full backend sau sửa provenance: **489 test pass, 0 failure/error/skip**, exit 0;
  lệnh `python -B -u -m unittest discover -s tests -p 'test_*.py' -v`, log
  `logs/f020-backend-provenance-final.log`. Docker Linux, PostgreSQL disposable,
  Playwright và Edge đã cấu hình; không có hai backend suites chạy đồng thời.
- Bốn test bổ sung sau discovery của lượt full: `python -B -m unittest
  test_f020_chat_context.FallbackContractTests` đạt **4/4**, không skip;
  production code không thay đổi sau lượt full. Bao phủ timeout summary/rewrite,
  summary quá dài và history giả system role.
- Frontend: `npm --prefix frontend test` đạt **133/133**, không skip;
  `run build`, `run lint`, `run format:check` đều exit 0.
- Tám browser scripts admin/auth/theme/workspace/llm/frontend-ux/F019/F020
  đều exit 0; F020 có vi-VN/en-US/ru-RU, preparing, keyboard stop, warnings/reload.
- Migration 0017: offline upgrade/downgrade SQL exit 0; apply/rollback/re-apply,
  owner isolation, retained provenance và F019 data preservation qua PostgreSQL tests.
- Review độc lập đã được xử lý bằng fault-injection RED→GREEN. Runtime legacy
  không được import/chạy/sửa; tái sử dụng hành vi giữ recent/tóm tắt prefix từ
  `references/backend/ruvie/utils/context_compaction.py`, và query từ history
  tham khảo `utils/middleware.py`/`utils/task.py`, thích nghi với ACL/provenance server.
- **F020-001 còn mở:** phần code/budget/output cap/deadline đã có test; chưa có
  bằng chứng context window và hỗ trợ `max_tokens` của endpoint triển khai thực.
  Đã hỏi người dùng, không suy từ model ID hoặc `/models`. Không chạy provider thật.
- Chưa áp dụng migration lên DB ứng dụng, chưa commit; không sửa `.env` hoặc file
  người dùng `specs/to-be/user-context-chat.md`. Không tạo kế hoạch mới.
