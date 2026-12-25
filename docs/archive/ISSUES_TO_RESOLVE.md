# Kimiko AI - Issues to Resolve

## Priority High (Already Resolved ✅)

| Issue | Title | Status |
|-------|-------|--------|
| #2 | Tiktoken-Integrated Token Counting | ✅ Resolved (Dec 2026) |
| #X | Vision Engine VRAM Optimization | ✅ Resolved (Dec 2026) |
| #X | Context Builder Deep Optimization | ✅ Resolved (Dec 2026) |
| #X | Debug Statement Cleanup (os/assistant.py) | ✅ Resolved (Dec 2026) |

## Priority Medium - New Issues to Create

### Issue: VISION-001 - Add Low-VRAM Configuration Mode
- **Component**: `src/kimiko/config.py`, `src/kimiko/services/vision_engine.py`
- **Description**: Add a `low_vram` mode preset that configures vision engine with aggressive image compression, reduced JPEG quality (70%), and maximum token savings for 4GB GPU cards.
- **Acceptance Criteria**:
  - User can set `KIMIKO_VRAM_MODE=low` in `.env`
  - Vision engine automatically uses quality=70, max_size=(800,800)
  - Context builder compresses history after 6 messages (vs 8 default)
  - All existing functionality preserved as fallback

### Issue: TOKEN-002 - Dynamic Model Warm-up Prevention
- **Component**: `src/kimiko/services/llm.py`, `src/kimiko/services/model_scheduler.py`
- **Description**: Implement dynamic model warm-up prevention that unloads chat models after 10 minutes of inactivity to free VRAM, while keeping vision models at "30s" timeout.
- **Acceptance Criteria**:
  - Model unloads after configurable idle time
  - Re-warm happens transparently on next request
  - No tokenizer state loss during warm-up/cool-down cycle
  - Configurable via `KIMIKO_MODEL_IDLE_TIMEOUT` env var

### Issue: CONTEXT-003 - Token Budget Predictor
- **Component**: `src/kimiko/core/context_builder.py`
- **Description**: Add a token budget predictor that estimates output tokens before generation and auto-truncates context if approaching model context window limit.
- **Acceptance Criteria**:
  - Predicts ~90% accurate token count for upcoming response
  - Auto-truncates lowest-priority section (typically compressed history) when 95% of window reached
  - Configurable threshold (`KIMIKO_CONTEXT_SAFETY_MARGIN`, default 0.95)
  - Logs budget warnings when approaching limits

### Issue: PLUGIN-004 - Plugin Performance Benchmarks
- **Component**: `src/kimiko/plugins/manager.py`, `src/kimiko/tools/executor.py`
- **Description**: Add plugin performance benchmarking that measures execution time, VRAM impact, and success rates for each registered plugin.
- **Acceptance Criteria**:
  - Each plugin has a performance profile (avg time, memory delta, error rate)
  - Plugin manager reports slowest/highest-memory plugins
  - Performance data stored in SQLite cache (`~/.kimiko/plugin_perf.db`)
  - UI dashboard can display plugin performance metrics

### Issue: SECURITY-005 - API Rate-Limit Per-Model Budgets
- **Component**: `src/kimiko/api/middleware/rate_limit.py`
- **Description**: Implement per-model rate limiting that accounts for different models' VRAM usage and token generation speeds.
- **Acceptance Criteria**:
  - Fast models (Qwen 3.5 4B) get higher RPM limit
  - Slow/heavy models (vision, legacy) get lower RPM limit
  - Rate limits dynamically adjust based on current VRAM availability
  - Per-IP and per-model token budget tracking

### Issue: MULTIUSER-006 - UUID-Isolated Plugin States
- **Component**: `src/kimiko/plugins/manager.py`
- **Description**: Ensure plugin states (toggles, hot-reload status, audit trails) are isolated per user UUID, preventing one user's plugin toggles from affecting others.
- **Acceptance Criteria**:
  - Plugin state stored per `user_id` in Redis or PostgreSQL
  - API routes validate user identity before loading plugin state
  - No cross-user plugin state leakage
  - Backward compatible: existing single-user state preserved

### Issue: API-007 - Response Compression for Streaming
- **Component**: `src/kimiko/services/llm.py`, `src/kimiko/api/`
- **Description**: Add gzip/deflate compression for LLM streaming responses to reduce bandwidth and improve perceived latency on slow connections.
- **Acceptance Criteria**:
  - SSE responses compressed with gzip when client accepts `Content-Encoding: gzip`
  - Automatic decompression on client (frontend) side
  - Configurable compression threshold (default: compress if response > 2KB)
  - No regression in streaming test suite

### Issue: DOCS-008 - Hardware Requirements Documentation
- **Component**: `docs/`, `README.md`
- **Description**: Add comprehensive hardware requirements and performance benchmarks table for different VRAM configurations.
- **Acceptance Criteria**:
  - Table showing: 4GB GPU, 6GB GPU, 8GB GPU, Integrated GPU (no dedicated VRAM)
  - Recommended `VISION_JPEG_QUALITY` per configuration
  - Recommended `TOKEN_MANAGER_TIKTOKEN` usage per configuration
  - Expected token budgets per model/context size
  - Link to optimization guide

## Priority Low - Nice-to-Have

### Issue: ANALYTICS-009 - Usage Analytics (Opt-in)
- **Component**: `src/kimiko/observability/`
- **Description**: Collect opt-in usage analytics (model names, VRAM usage, feature usage) to prioritize future optimizations.
- **Acceptance Criteria**:
  - Opt-in via `KIMIKO_ANALYTICS_CONSENT=true` env var
  - No personally identifiable information collected
  - Data stored anonymously, removable via API
  - GDPR/RCC compliant

### Issue: THEME-010 - Dark/Light Theme Support for Dashboard
- **Component**: `web/src/`
- **Description**: Add CSS theme variables and toggle for the Next.js dashboard to support dark mode.
- **Acceptance Criteria**:
  - Theme toggle in dashboard header
  - All UI elements respect `color-scheme` CSS property
  - No breaking changes to existing UI
  - Preference stored in user session

### Issue: I18N-011 - Basic i18n Support
- **Component**: `src/kimiko/i18n/`
- **Description**: Add basic internationalization support for system prompts and error messages.
- **Acceptance Criteria**:
  - English as default language
  - Configurable via `KIMIKO_LANGUAGE=en` env var
  - At least 3 translation keys implemented (greeting, error, system prompt header)
  - No API breaking changes

---

## How to Use This File

1. **Create GitHub Issues**: Copy each issue format to `gh issue create` or your GitHub web UI
2. **Link to Code**: Reference the relevant files and PR numbers when creating PRs
3. **Track Progress**: Use the ✅/🟡/❌ status to track resolution
4. **Reference in Commits**: Use `fix(VISION-001): ...` in commit messages

## Resolution Workflow

1. **Pick issue** from the list above
2. **Create branch**: `issue/VISION-001-description`
3. **Implement fix** in designated component
4. **Run tests**: `python -m pytest tests/ --ignore=tests/test_plugin_manager.py --ignore=tests/test_document_upload.py --ignore=tests/test_observability.py -q`
5. **Merge** to main via squash merge
6. **Close issue** with `Closes #VISION-001` in PR body

---

*Last updated: Tue Dec 15 2026*
*Total issues: 11 (2 high priority resolved, 9 medium/low priority)*