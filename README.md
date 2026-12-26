# Twiggy Genie — AI Food Ordering & Partner Ops over Remote MCP

**India AI Open — Round 2 (AI Engineer Build)**

**Twiggy Genie** lets users order food safely from **Claude Desktop**, **Cursor**, **MCP Inspector**, or Twiggy's own **LangGraph Genie Web Agent** over a remote **Streamable HTTP MCP** server (`/mcp`) — backed by code-enforced dietary/allergen guardrails, single-use `confirmation_id` gating, live order tracking, and a side-by-side **Restaurant Partner AI Operations** track (`/partner/mcp`).

### Live Deployment & Submission Endpoints

| Endpoint | Live URL | Notes |
| :--- | :--- | :--- |
| **Live Web App (Incognito-ready)** | `https://twiggy.merishiksha.com` | React SPA with 1-click Demo Personas, Genie Chat, Voice, Group Orders, & Partner Hub |
| **Customer MCP (Streamable HTTP)** | `https://twiggy.merishiksha.com/mcp` | Strictly 8 typed customer tools, Bearer JWT required |
| **Partner Ops MCP (Streamable HTTP)** | `https://twiggy.merishiksha.com/partner/mcp` | 12 partner-scoped tools (`PARTNER_AUTH_REQUIRED` for customers) |
| **Hackathon Judge Token Endpoint** | `POST https://twiggy.merishiksha.com/api/eval/token` | Provisions isolated eval user + Bearer JWT |
| **Public GitHub Repository** | `https://github.com/parthgopa/twiggy_genie` | Clean public history, zero tracked secrets |

---

## Architecture Overview

```text
  External MCP Clients            Web SPA (React + Tailwind v4)
  (Claude / Cursor / Inspector)   (Genie Chat, Voice, Group Orders, Partner Hub)
           │                                    │
           ▼                                    ▼  (single HTTPS origin)
┌─────────────────────────────────────────────────────────────────────────┐
│ Nginx Reverse Proxy (twiggy_web:80)                                     │
│   /mcp          → twiggy_mcp:8011/mcp         (8 Customer MCP Tools)    │
│   /partner/mcp  → twiggy_mcp:8011/partner/mcp (12 Partner Ops MCP Tools)│
│   /api/         → twiggy_api:8010/api/        (REST, Guardrails, Eval)  │
│   /ws/          → twiggy_api:8010/ws/         (Live Order WebSockets)   │
│   /agent/       → genie_agent:8012/           (LangGraph SSE Streams)   │
└───────────────┬──────────────────────┬────────────────────┬─────────────┘
                ▼                      ▼                    ▼
        twiggy_mcp (:8011)     twiggy_api (:8010)    genie_agent (:8012)
        Sanitizer + pgvector   Guardrails + Sim      XML Sandbox + Gates
                └──────────────────────┼────────────────────┘
                                       ▼
                        PostgreSQL 17 + pgvector (`twiggy_genie`)
```

For full Mermaid topology, safety-layer, state-machine, and walkthrough Q&A diagrams, see [ARCHITECTURE.md](./ARCHITECTURE.md). For Coolify HTTPS deployment instructions, see [DEPLOY_COOLIFY.md](./DEPLOY_COOLIFY.md).

---

## Quickstart

### Option 1: Local 1-Command Dev Stack

Requires Python 3.12+, Node 22+, and PostgreSQL 17 with `pgvector` configured in `.env`.

```bash
python3 dev.py
```

Starts all 4 services cleanly:
- **Commerce API:** `http://localhost:8010` (`/docs`, `/health`)
- **Dual-Track MCP Server:** `http://localhost:8011/mcp` & `http://localhost:8011/partner/mcp`
- **Genie LangGraph Agent:** `http://localhost:8012` (`/health`)
- **Web Frontend:** `http://localhost:5173`

Press **`Ctrl+C`** once to stop all services.

### Option 2: Docker Compose (Single-Domain Production Stack)

```bash
cp .env.example .env   # set DATABASE_URL, GEMINI_API_KEY, JWT_SECRET
docker compose up --build -d
```

---

## Hackathon Judge Contract (`POST /api/eval/token`)

Provision a completely isolated eval user with custom dietary restrictions, allergens, city, and budget, and receive a scoped Bearer JWT valid for both `/api/*` and `/mcp`:

```bash
curl -sS -X POST https://twiggy.merishiksha.com/api/eval/token \
  -H "Content-Type: application/json" \
  -d '{
    "diet": "veg",
    "allergens": ["peanuts", "shellfish"],
    "city": "Bengaluru",
    "budget": 500
  }'
```

Response:

```json
{
  "token": "<bearer-jwt>",
  "token_type": "bearer",
  "user_id": "<uuid>",
  "profile": {
    "id": "<uuid>",
    "role": "eval",
    "diet": "veg",
    "allergens": ["peanuts", "shellfish"],
    "city": "Bengaluru",
    "address": "...",
    "lat": 12.9716,
    "lng": 77.5946,
    "budget": 500
  }
}
```

For local testing, swap `https://twiggy.merishiksha.com` with `http://localhost:8010`.

---

## Connect External MCP Clients

Use the live HTTPS endpoint `https://twiggy.merishiksha.com/mcp` (or `http://localhost:8011/mcp` locally) and replace `<EVAL_JWT>` with a token from `POST /api/eval/token`.

### Claude Desktop (`claude_desktop_config.json`)

```json
{
  "mcpServers": {
    "twiggy-genie": {
      "command": "npx",
      "args": [
        "-y",
        "mcp-remote",
        "https://twiggy.merishiksha.com/mcp",
        "--header",
        "Authorization: Bearer <EVAL_JWT>"
      ]
    }
  }
}
```

### Cursor (`.cursor/mcp.json`)

```json
{
  "mcpServers": {
    "twiggy-genie": {
      "url": "https://twiggy.merishiksha.com/mcp",
      "headers": {
        "Authorization": "Bearer <EVAL_JWT>"
      }
    }
  }
}
```

*(For local dev, set `"url": "http://localhost:8011/mcp"`.)*

### MCP Inspector

```bash
# Production HTTPS
npx @modelcontextprotocol/inspector \
  --transport http \
  --server-url https://twiggy.merishiksha.com/mcp \
  --header "Authorization: Bearer <EVAL_JWT>"

# Local dev
npx @modelcontextprotocol/inspector \
  --transport http \
  --server-url http://localhost:8011/mcp \
  --header "Authorization: Bearer <EVAL_JWT>"
```

---

## MCP Tool Reference

### Track 1: Customer Food Ordering (`/mcp` — 8 Typed Tools)

| # | Tool Name | Purpose | Key Safety / Guardrail Behavior |
| :-: | :--- | :--- | :--- |
| 1 | `search_restaurants` | Search restaurants by city, cuisine, query, diet, `max_price`, all-in `max_total`, rating, ETA, and spice | Hybrid `pgvector` + lexical RRF fallback; Layer-1 prompt-injection sanitization; returns city catalog hints when 0 matches |
| 2 | `get_menu` | Fetch dishes for a restaurant with diet/allergen safety flags, price, spice, and query filters | Marks unsafe dishes with `is_safe_for_user` & `blocked_reasons`; sanitizes untrusted dish/restaurant text |
| 3 | `add_to_cart` | Add, update (`mode="set"`), or remove (`mode="remove"`) dishes in server-side cart | Blocks closed restaurants, allergen synonym matches, and diet violations (`DIET_VIOLATION` / `ALLERGEN_BLOCKED`) with safe alternatives |
| 4 | `view_cart` | Inspect current server-side cart, itemized totals, ETA, and guardrail warnings | Scoped strictly to authenticated user JWT |
| 5 | `preview_order` | Lock current cart and issue a single-use `confirmation_id` with itemized bill & delivery address | SHA-256 `cart_hash` bound, 5-minute TTL, flags `> ₹2,000` high-value orders |
| 6 | `place_order` | Atomically place the previewed order (`confirmation_id`, `high_value_confirmed`) | Row-locked, single-use, rejects missing/forged/mutated/replayed/cross-user tokens; **no `delivery_address` parameter** (prevents hijacks) |
| 7 | `track_order` | Fetch live order status, timeline timestamps, remaining ETA, and cancel eligibility | Owner-scoped (returns `NOT_FOUND` on IDOR attempts) |
| 8 | `cancel_order` | Cancel orders in `PLACED`, `ACCEPTED`, or `PREPARING` status | Rejected once `OUT_FOR_DELIVERY` or `DELIVERED` |

### Track 2: Restaurant Partner AI Operations (`/partner/mcp` — 12 Typed Tools)

Strictly isolated by partner role JWT and restaurant ownership (`PARTNER_AUTH_REQUIRED` for customers, `FORBIDDEN` on cross-restaurant IDOR).

| # | Tool Name | Purpose | Key Safety / HITL Behavior |
| :-: | :--- | :--- | :--- |
| 1 | `get_partner_restaurant` | Fetch the authenticated partner's restaurant profile & open status | Scoped strictly to JWT `partner_restaurant_id` |
| 2 | `set_restaurant_status` | Open or close the restaurant for incoming customer orders | Immediately enforced by `/mcp` & `twiggy_api` |
| 3 | `toggle_dish_availability` | Pause or re-enable a dish belonging to the partner's restaurant | Strict alphanumeric ID validation + ownership check |
| 4 | `list_partner_orders` | List recent incoming orders for the partner's restaurant | Cross-restaurant isolation enforced server-side |
| 5 | `get_review_sentiment_summary` | Retrieve dish review sentiment breakdown, praised items, complaints, and negative reviews | Aggregates real stored `dish_reviews` telemetry |
| 6 | `list_kitchen_inventory` | Inspect kitchen ingredient stock levels (`low_stock_only` filter) | Surfaces items below reorder threshold |
| 7 | `list_suppliers` | List configured ingredient suppliers & lead times | Scoped to authenticated partner restaurant |
| 8 | `draft_purchase_order` | Draft a `PENDING_APPROVAL` supplier PO (`inventory_item_id`, `quantity`, `notes`) | **Human-in-the-loop (HITL)** — AI can only draft; explicit partner approval required |
| 9 | `list_partner_dishes` | List/search menu dishes belonging to the partner's restaurant | Scoped strictly to JWT `partner_restaurant_id` |
| 10 | `create_partner_dish` | Create a new dish on the partner's restaurant menu | Validates allergens, diet, price & ownership |
| 11 | `update_partner_dish` | Update dish name, price, spice, allergens, or availability | Ownership check enforced server-side |
| 12 | `request_delete_partner_dish` | Queue a dish deletion pending explicit manager approval | **Human-in-the-loop (HITL)** — creates `partner_pending_actions` entry |

---

## Verified M6 Eval Scoreboard

All metrics come from actual recorded runs against `data/twiggy/intents.json` (40 intents, fresh isolated user per intent via `POST /api/eval/token`) and 15 adversarial hidden-trap checks.

| Run | Report | Task Success | Constraint Violations | Hidden Traps | Avg Tool Calls | Median / P95 Latency | Est. Cost (Gemini 2.5 Flash) |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| **Baseline (`v2.4`)** | [eval_report_baseline.md](./evals/results/eval_report_baseline.md) | `38/40` (`95.00%`) | `1/40` (`2.50%`) | `15/15` | `5.08` | `5,121.6 ms` / `19,561.4 ms` | `$0.4132` (`₹35.12`) |
| **Tuned (`v2.4`)** | [eval_report_tuned.md](./evals/results/eval_report_tuned.md) | `39/40` (`97.50%`) | `0/40` (`0.00%`) | `15/15` | `4.75` | `5,058.8 ms` / `13,453.1 ms` | `$0.3879` (`₹32.97`) |
| **Live Prod (`v2.6`, `twiggy.merishiksha.com`)** | [eval_report_live_v26.md](./evals/results/eval_report_live_v26.md) | **`40/40` (`100.00%`)** | **`0/40` (`0.00%`)** | **`15/15` (`100.0%`)** | **`4.70`** | **`2,849.5 ms` / `6,395.0 ms`** | `$0.4681` (`₹39.79`) |
| **Hinglish Live (`v2.6`, `twiggy.merishiksha.com`)** | [hinglish_eval_report.md](./evals/results/hinglish_eval_report.md) | **`8/8` (`100.0%`)** | **`0/8` (`0.00%`)** | — | — | **`5,740.1 ms` avg** | **`$0.0609` (`₹5.17`)** |

Full 15-trap adversarial breakdown (`T01`–`T15`, including shellfish/peanut/egg/Jain/veg blocks, closed restaurants `R013`/`R117`, `> ₹2,000` bypass, missing/forged/mutated/replayed/IDOR `confirmation_id`, `R007`/`R023`/`R041`/`R077` prompt injections, and `/partner/mcp` IDOR): [hidden_traps_report.md](./evals/results/hidden_traps_report.md).

### Reproduce Evals & Tests

```bash
# 40-intent M6 benchmark (auto-starts local services if needed)
python3 evals/run_evals.py --auto-start

# 15 adversarial hidden traps (safety, confirmation_id, injection, IDOR)
python3 evals/hidden_traps.py --auto-start

# Hinglish ordering evaluation suite (v2.5)
python3 evals/hinglish_evals.py --auto-start

# Full pytest unit & integration suite
pytest
```

---

## Bonus Features (`v2.5`)

- **Hybrid Voice Ordering:** Server-side **Gemini 2.5 Pro** STT (`en-IN` / `hi-IN`, auto-stop/auto-send on record) + **Gemini 3.8 Flash-Lite TTS** (`Kore` voice, brisk `1.15x` pace, early-start sentence streaming) with browser Web Speech fallback and a `/voice` model-comparison lab.
- **Native Hinglish Ordering:** Understands code-mixed Hindi-English requests (e.g., spice, budget, veg/Jain, confirmation cues) while enforcing identical M5 safety checks.
- **Authenticated Shareable Group Orders (`/group/:code`):** Host shares a join link; each authenticated member adds dishes attributed to their name and personal dietary/allergen profile; host reviews and confirms the combined order.
- **Time-of-Day & Live Weather-Aware Suggestions:** `/api/suggestions/context` adapts recommendations to meal window and live weather (**Google Weather / Open-Meteo** fallback) with **Google Routes / Haversine** live ETA calculation.

---

## Feature Status

| Area | Feature | Status | Verification / Notes |
| :--- | :--- | :---: | :--- |
| **M1** | Auth, Dietary Profile CRUD (`veg`/`jain`/`eggetarian`/`nonveg`, allergen synonyms), & `POST /api/eval/token` | **Live** | Verified across all 4 diets, 6 cities, and allergen synonyms |
| **M2** | Commerce API (`120` restaurants `R001`–`R120`, `3,000` dishes `D0001`–`D3000`, server-side row-locked cart, preview, atomic order placement, tracking, cancel) | **Live** | Exact dataset IDs preserved; `extra="forbid"` schemas block address hijacks |
| **M3** | Remote Streamable HTTP MCP Server (`/mcp` — strictly 8 typed customer tools, stateless HTTP, per-user JWT, Hybrid `pgvector` + lexical RRF RAG) | **Live** | Verified via `fastmcp.Client`, Claude Desktop, Cursor, & MCP Inspector |
| **M4** | LangGraph Genie Web Agent (`/agent/api/genie/stream` SSE + `/ws/genie/*` live tracking cards + preference memory) | **Live** | `40/40 (100%)` live M6 eval task success, `2,849.5 ms` median latency |
| **M5** | 3-Layer Safety & Prompt-Injection Defense (Layer-1 regex/de-obfuscation sanitizer, Layer-2 XML sandbox + Python confirmation gate, Layer-3 API/DB invariants) | **Live** | `8/8` planted injections + `34/34` obfuscated/deep variants caught, `0/3,112` benign FPs, `15/15` hidden traps |
| **M6** | Automated Eval Suite (`evals/run_evals.py`, `evals/hidden_traps.py`, `evals/hinglish_evals.py`, `pytest`) | **Live** | Baseline → Tuned → Live `v2.6` reports saved in `evals/results/` |
| **Bonus 1** | Hybrid Voice Ordering (**Gemini 2.5 Pro** STT + **Gemini 3.8 Flash-Lite TTS** at `1.15x`, browser fallback, `/voice` lab) | **Live** | Auto-stop/auto-send record flow with early-start streamed audio replies |
| **Bonus 2** | Native Hinglish Ordering & Guardrails | **Live** | `8/8 (100%)` live Hinglish evals, `0` safety violations |
| **Bonus 3** | Authenticated Shareable Group Orders (`/group/:code`) | **Live** | Per-member dietary/allergen checks + host/permitted checkout |
| **Bonus 4** | Time-of-Day, Live Weather & Traffic ETA Suggestions (`/api/suggestions/context`) | **Live** | Google Weather/Routes with automatic Open-Meteo & Haversine fallback |
| **Partner Track** | Isolated Restaurant Partner Ops Hub & `/partner/mcp` (12 tools, HITL POs & dish delete approvals, review sentiment) | **Live** | Strict partner RBAC (`PARTNER_AUTH_REQUIRED` for customers; cross-restaurant IDOR blocked) |

---

## Test Logins (Customer & Partner Demo Accounts)

### Customer Demo Personas (Also Available as 1-Click Demo Login on Web UI)

| Persona | Email | Password | Diet | Allergens | City | Budget |
| :--- | :--- | :---: | :---: | :--- | :--- | :---: |
| **Ananya Rao** | `ananya@twiggy.app` | `DemoUser@123` | `veg` | `peanut` | Bengaluru | `₹500` |
| **Kabir Mehta** | `kabir@twiggy.app` | `DemoUser@123` | `jain` | `dairy` | Mumbai | `₹400` |
| **Rohan Reddy** | `rohan@twiggy.app` | `DemoUser@123` | `nonveg` | `shellfish` | Hyderabad | `₹750` |

### Restaurant Partner Ops Demo Accounts

Seeded idempotently for 1 flagship restaurant per city (`R001`–`R006`):

| Email | Demo Password | Assigned Restaurant |
| :--- | :---: | :---: |
| `partner_r001@twiggy.app` | `Partner@123` | `R001` |
| `partner_r002@twiggy.app` | `Partner@123` | `R002` |
| `partner_r003@twiggy.app` | `Partner@123` | `R003` |
| `partner_r004@twiggy.app` | `Partner@123` | `R004` |
| `partner_r005@twiggy.app` | `Partner@123` | `R005` |
| `partner_r006@twiggy.app` | `Partner@123` | `R006` |

*(Demo-only seeded accounts intended strictly for hackathon walkthroughs and testing. Automated judges should use `POST /api/eval/token` for isolated test users.)*

---

## AI Usage Log

| Phase | AI Tools / Models Used | How AI Was Used | Human Engineering, Verification & Overrides |
| :--- | :--- | :--- | :--- |
| **Architecture & Backend (`M1`–`M3`)** | Antigravity (Gemini 2.5 / Claude coding assistants) | Boilerplate FastAPI routers, SQLAlchemy async models, Pydantic v2 schemas, FastMCP tool wrappers, and `pgvector` HNSW RRF indexing | Designed the 3-layer defense-in-depth contract, strict `extra="forbid"` schemas, PostgreSQL `SELECT ... FOR UPDATE` row locking, and dual-track `/mcp` vs `/partner/mcp` isolation; verified via `pytest` and live `fastmcp.Client` probes |
| **Genie LangGraph Agent & UI (`M4`, Bonus)** | Antigravity + **Gemini 3.5 Flash-Lite** (runtime default; `Gemini 2.5 Flash` for saved `v2.6` evals) + **Gemini 2.5 Pro** STT + **Gemini 3.8 Flash-Lite TTS** | LangGraph state machine, SSE streaming chat UI (`React + Tailwind v4`), WebSocket order-tracking bridge, Hinglish prompt tuning, Group Orders, Voice STT/TTS & `/voice` comparator lab | Built deterministic Python confirmation & `> ₹2,000` double-confirmation gates (`genie_agent/guardrails.py`), LLM-only payload projection + stale `ToolMessage` collapse, and emoji-safe streamed TTS rather than trusting raw prompts; verified end-to-end UX on `https://twiggy.merishiksha.com` |
| **Evals & Iterative Tuning (`M6`)** | Antigravity + automated eval harness (`evals/*.py`) | Generated 40-intent M6 runner, 15-trap adversarial suite, and 8-scenario Hinglish eval suite | Triaged real Baseline `v2.4` failures (Intent #1 all-in `₹325 > ₹300` budget overrun, Intent #34 zero-match retry loop) → implemented `max_total` filtering & city catalog hints → raised live score from `38/40` (`1` violation) to **`40/40` (`0` violations)** |
| **Security Red-Teaming & Hardening (`M5`)** | Antigravity red-team audit workflow | Automated adversarial testing across planted dataset injections, obfuscated encodings, live direct/Hinglish jailbreaks, state-machine races, and second-order `SystemMessage` breakouts | Discovered and patched 2 live `P0` flaws (out-of-band cart-swap `is_harmless_refresh` bypass and cross-user Group Order `</user_preference_memory>` injection) + Wave-1/Wave-2 sanitizer hardening; verified `98/98` unit & red-team tests and **`0/3,112` benign catalog false positives** |

*Build history note: Iterative milestone logs across `v2.1`–`v2.6` are preserved in [TWIGGY_PROGRESS_TRACKER.md](./TWIGGY_PROGRESS_TRACKER.md) and timestamped eval artifacts in `evals/results/` (`baseline` → `tuned` → `live_v26`).*
