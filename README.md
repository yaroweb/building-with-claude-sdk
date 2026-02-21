# 🔬 Research Agent

A production-ready AI research agent built with the **Claude Agent SDK** and a **Streamlit web UI**. Ask any research question — the agent autonomously searches the web, downloads relevant PDF papers into a dedicated folder per query, and synthesises findings with citations.

---

## Features

- **Conversational web search** via Tavily API (academic-depth results)
- **Automatic PDF download** — every search creates its own folder under `papers/`
- **Live streaming UI** with real-time tool-call activity badges
- **Built-in PDF viewer** — click any paper in the sidebar to read it inline
- **Folder tree panel** — all query folders visible at a glance, newest first
- **Cost & latency tracking** shown per response

---

## Architecture

```
research_agent.py               # Step 1 — stateless one-shot queries
research_agent_conversational.py # Step 2 — multi-turn with session memory
research_agent_tools.py         # Step 3 — web search + PDF download tools
research_agent_autonomous.py    # Step 4 — fully autonomous goal → report
research_agent_unified.py       # Master CLI with all modes
streamlit_app.py                # Production Streamlit web interface
papers/
└── {query}_{timestamp}/        # One folder per search query
    ├── paper1.pdf
    └── paper2.pdf
reports/                        # Auto-generated markdown research reports
```

### SDK Patterns Used

| Step | Pattern | Memory | Tools |
|------|---------|--------|-------|
| 1 | `query()` — stateless | ✗ | ✗ |
| 2 | `ClaudeSDKClient` — multi-turn | ✓ | ✗ |
| 3 | Custom MCP tools via `@tool` + `create_sdk_mcp_server()` | ✓ | ✓ |
| 4 | Autonomous multi-phase agent | ✓ | ✓ |

---

## Quick Start

### 1. Clone & install

```bash
git clone https://github.com/YOUR_USERNAME/REPO_NAME.git
cd REPO_NAME
python -m venv venv
source venv/bin/activate      # Windows: venv\Scripts\activate
pip install -r requirements.txt
```

### 2. Set API keys

```bash
cp .env.example .env
# Edit .env and add your keys:
#   ANTHROPIC_API_KEY=sk-ant-api03-...
#   TAVILY_API_KEY=tvly-...
```

Get your keys:
- **Anthropic**: https://console.anthropic.com/
- **Tavily** (free tier): https://tavily.com

### 3. Launch the web UI

```bash
source venv/bin/activate
unset CLAUDECODE          # required when running inside Claude Code
streamlit run streamlit_app.py
```

Open **http://localhost:8501** in your browser.

### 4. Or run the CLI agents

```bash
python research_agent.py                      # Step 1 — quick query
python research_agent_conversational.py       # Step 2 — conversation
python research_agent_tools.py                # Step 3 — search + download
python research_agent_autonomous.py           # Step 4 — autonomous research
python research_agent_unified.py              # All modes in one menu
```

---

## Web UI Overview

```
┌──────────────────────┬─────────────────────────────────────────────────┐
│  🔬 Research Agent   │  Chat Area                                      │
│  ──────────────────  │                                                 │
│  📂 security_Linux…  │  [User] Kali Linux pentest techniques 2025      │
│    📄 S3-SECURITY-…  │                                                 │
│    📄 pentest-bri…   │  [Agent]                                        │
│  📂 Onboarding_k8s…  │   🔍 Searching: Kali Linux pentest 2025         │
│    📄 whitepaper-…   │   🔍 Searching: CVE-2024-1086 privilege escal…  │
│    📄 terraform-k8…  │   📥 Downloading PDFs → security_Linux_Kali_…   │
│    📄 ovhcloud-k8s…  │                                                 │
│                      │   ### Overview                                  │
│  Papers    Queries   │   Kali Linux 2025.4 ships 600+ tools covering   │
│     11        2      │   exploitation, recon, wireless & cloud…        │
│                      │                                                 │
│  [Clear Chat]        │  [Type your research question…]          [→]   │
└──────────────────────┴─────────────────────────────────────────────────┘
```

---

## Dependencies

```
claude-agent-sdk==0.1.39   # Anthropic Agent SDK
tavily-python==0.7.21      # Web search API
httpx==0.28.1              # Async HTTP for PDF downloads
python-dotenv==1.0.1       # .env file loader
streamlit>=1.40.0          # Web UI framework
```

---

## Known Issues

- SDK v0.1.39 occasionally throws `Unknown message type: rate_limit_event` — caught and suppressed internally.
- Very large PDFs (> 50 MB) may be slow to render in the built-in viewer.

---

## License

MIT
