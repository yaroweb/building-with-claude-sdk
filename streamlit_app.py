"""
Research Agent — Production Web Interface
==========================================
Streamlit UI for the Claude research agent with:
  - Per-query dedicated paper folders
  - Live streaming with tool-call activity badges
  - Left-panel folder tree with clickable PDF viewer
  - Elegant dark theme
"""

import asyncio
import base64
import os
import re
import threading
import time
from datetime import datetime
from pathlib import Path
from queue import Empty, Queue
from typing import Any

import httpx
import streamlit as st
from claude_agent_sdk import (
    AssistantMessage,
    ClaudeAgentOptions,
    ClaudeSDKClient,
    ResultMessage,
    TextBlock,
    ToolUseBlock,
    create_sdk_mcp_server,
    tool,
)
from dotenv import load_dotenv
from tavily import TavilyClient

# ─────────────────────────────────────────────────────────────
# Configuration
# ─────────────────────────────────────────────────────────────
load_dotenv()

BASE_DIR   = Path(__file__).parent
PAPERS_DIR = BASE_DIR / "papers"
PAPERS_DIR.mkdir(exist_ok=True)

ANTHROPIC_KEY = os.environ.get("ANTHROPIC_API_KEY", "")
TAVILY_KEY    = os.environ.get("TAVILY_API_KEY", "")
MODEL         = "claude-sonnet-4-5-20250929"

SYSTEM_TEMPLATE = """\
You are an expert technical research agent specialising in cybersecurity, \
penetration testing, and Kubernetes/cloud-native infrastructure. \
You have web search and PDF download tools.

## Workflow for every user query
1. Run 2–4 targeted searches with `tavily_search` (always use search_depth="advanced").
2. After each search, download all found PDFs, whitepapers, and CVE reports with `download_pdfs`.
   ⚠️  CRITICAL: every `download_pdfs` call MUST have target_folder="{folder}"
3. Write a concise but thorough markdown summary:
   - **Overview** — threat landscape or technology context in 2–3 sentences
   - **Key Findings** — technical insights: CVEs, exploits, mitigations, configs
   - **Downloaded Papers** — list of saved files
   - **References** — numbered list with title + URL

## Rules
- Always set target_folder="{folder}" — never omit it
- Cite every claim with title + URL
- Search with varied terminology: CVE IDs, tool names, RFC/CIS benchmark numbers
- Distinguish official docs / CVE advisories from blog posts and opinion pieces
"""


# ─────────────────────────────────────────────────────────────
# MCP Tools
# ─────────────────────────────────────────────────────────────

@tool(
    "tavily_search",
    "Search the web for research papers, articles, and PDFs on a topic. "
    "Returns titles, URLs, snippets, and relevance scores. "
    "Use search_depth='advanced' for academic results.",
    {"query": str, "search_depth": str, "max_results": int},
)
async def tavily_search(args: dict[str, Any]) -> dict[str, Any]:
    q      = args.get("query", "")
    depth  = args.get("search_depth", "advanced")
    n      = args.get("max_results", 10)

    if not TAVILY_KEY:
        return {
            "content": [{"type": "text", "text": "Error: TAVILY_API_KEY not set."}],
            "is_error": True,
        }

    try:
        client = TavilyClient(api_key=TAVILY_KEY)
        resp   = client.search(
            query=q, search_depth=depth, topic="general",
            max_results=n, include_answer="advanced", include_raw_content=False,
        )
        results = resp.get("results", [])
        answer  = resp.get("answer", "")

        lines = [f"## Search: {q}", f"Found {len(results)} results.\n"]
        if answer:
            lines.append(f"**Summary:** {answer}\n")

        pdf_urls: list[str] = []
        for i, r in enumerate(results, 1):
            url     = r.get("url", "")
            title   = r.get("title", "Untitled")
            snippet = r.get("content", "")[:300]
            score   = r.get("score", 0)
            is_pdf  = url.lower().endswith(".pdf")
            lines += [
                f"### {i}. {title}",
                f"- URL: {url}  |  Score: {score:.3f}  |  PDF: {'✓' if is_pdf else '✗'}",
                f"- {snippet}\n",
            ]
            if is_pdf:
                pdf_urls.append(url)

        if pdf_urls:
            lines.append(f"\n**PDF URLs found ({len(pdf_urls)}):**")
            lines += [f"  - {u}" for u in pdf_urls]

        return {"content": [{"type": "text", "text": "\n".join(lines)}]}

    except Exception as e:
        return {
            "content": [{"type": "text", "text": f"Search error: {e}"}],
            "is_error": True,
        }


@tool(
    "download_pdfs",
    "Download PDF files from URLs and save them to a specified folder. "
    "Pass URLs as a comma-separated string. "
    "ALWAYS set target_folder to the query-specific folder provided in the system prompt.",
    {"urls": str, "target_folder": str},
)
async def download_pdfs(args: dict[str, Any]) -> dict[str, Any]:
    raw    = args.get("urls", "")
    folder = Path(args.get("target_folder", str(PAPERS_DIR)))
    urls   = [
        u.strip()
        for u in re.split(r"[,\n\s]+", raw)
        if u.strip().startswith("http")
    ]

    if not urls:
        return {
            "content": [{"type": "text", "text": "No valid URLs provided."}],
            "is_error": True,
        }

    folder.mkdir(parents=True, exist_ok=True)
    downloaded: list[dict] = []
    failed: list[dict]     = []

    async with httpx.AsyncClient(follow_redirects=True, timeout=60.0) as http:
        for url in urls:
            try:
                r  = await http.get(url)
                r.raise_for_status()
                ct = r.headers.get("content-type", "")

                if "pdf" not in ct and not url.lower().endswith(".pdf"):
                    failed.append({"url": url, "reason": f"Not a PDF ({ct})"})
                    continue

                fname = re.sub(r"[^\w\-.]", "_", url.split("/")[-1].split("?")[0])
                if not fname.lower().endswith(".pdf"):
                    fname += ".pdf"

                fp = folder / fname
                n  = 1
                while fp.exists():
                    fp = folder / f"{fp.stem}_{n}.pdf"
                    n += 1

                fp.write_bytes(r.content)
                downloaded.append({"name": fp.name, "size": round(len(r.content) / 1024, 1)})

            except Exception as e:
                failed.append({"url": url, "reason": str(e)})

    lines = ["## Download Results"]
    if downloaded:
        lines += [f"✅ **{d['name']}** ({d['size']} KB)" for d in downloaded]
    if failed:
        lines += [f"❌ {f['url']}: {f['reason']}" for f in failed]
    lines.append(f"\n📁 Saved to: `{folder.resolve()}`")

    return {"content": [{"type": "text", "text": "\n".join(lines)}]}


# Bundle tools into a single MCP server (created once at module level)
_research_server = create_sdk_mcp_server(
    name="research",
    version="1.0.0",
    tools=[tavily_search, download_pdfs],
)


# ─────────────────────────────────────────────────────────────
# Agent backend
# ─────────────────────────────────────────────────────────────

def make_query_folder(query: str) -> Path:
    """Create a timestamped, query-named subfolder inside papers/."""
    safe = re.sub(r"[^\w\s-]", "", query).strip()[:40]
    safe = re.sub(r"\s+", "_", safe) or "query"
    ts   = datetime.now().strftime("%Y%m%d_%H%M%S")
    folder = PAPERS_DIR / f"{safe}_{ts}"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def run_agent(prompt: str, folder: Path, evt_q: Queue) -> None:
    """
    Run the async research agent in a background thread.
    Events pushed to evt_q: ("msg", message) | ("err", str) | ("done", None)
    """
    async def _run() -> None:
        sys_prompt = SYSTEM_TEMPLATE.format(folder=folder)
        opts = ClaudeAgentOptions(
            system_prompt=sys_prompt,
            model=MODEL,
            mcp_servers={"research": _research_server},
            allowed_tools=[
                "mcp__research__tavily_search",
                "mcp__research__download_pdfs",
            ],
        )
        try:
            async with ClaudeSDKClient(options=opts) as client:
                await client.query(prompt)
                try:
                    async for msg in client.receive_response():
                        evt_q.put(("msg", msg))
                except Exception as e:
                    if "Unknown message type" not in str(e):
                        evt_q.put(("err", str(e)))
        except Exception as e:
            evt_q.put(("err", str(e)))
        finally:
            evt_q.put(("done", None))

    asyncio.run(_run())


# ─────────────────────────────────────────────────────────────
# UI helpers
# ─────────────────────────────────────────────────────────────

def get_paper_tree() -> dict[str, list[Path]]:
    """Scan papers/ and return {folder_key: [pdf_paths]}, newest folders first."""
    tree: dict[str, list[Path]] = {}
    if not PAPERS_DIR.exists():
        return tree

    # Per-query subfolders — newest first
    for folder in sorted(
        (f for f in PAPERS_DIR.iterdir() if f.is_dir()),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    ):
        pdfs = sorted(folder.glob("*.pdf"))
        if pdfs:
            tree[folder.name] = pdfs

    # Legacy flat PDFs directly in papers/
    flat = sorted(PAPERS_DIR.glob("*.pdf"))
    if flat:
        tree["__legacy__"] = flat

    return tree


def nice_label(folder_name: str) -> str:
    """Convert raw folder name to a readable title."""
    label = re.sub(r"_\d{8}_\d{6}$", "", folder_name)
    return label.replace("_", " ").strip().title()


def folder_ts(folder_name: str) -> str:
    """Extract human-readable timestamp from folder name."""
    m = re.search(r"(\d{8})_(\d{6})$", folder_name)
    if m:
        try:
            dt = datetime.strptime(f"{m.group(1)}_{m.group(2)}", "%Y%m%d_%H%M%S")
            return dt.strftime("%b %d · %H:%M")
        except ValueError:
            pass
    return ""


def render_pdf(path: Path) -> None:
    """Embed a PDF as a base64 iframe."""
    try:
        b64 = base64.b64encode(path.read_bytes()).decode()
        html = (
            f'<iframe src="data:application/pdf;base64,{b64}'
            f'#toolbar=1&navpanes=0&scrollbar=1" '
            f'width="100%" height="700" '
            f'style="border:none; border-radius:0 0 10px 10px;"></iframe>'
        )
        st.markdown(html, unsafe_allow_html=True)
    except Exception as e:
        st.error(f"Could not load PDF: {e}")


# ─────────────────────────────────────────────────────────────
# CSS
# ─────────────────────────────────────────────────────────────

_CSS = """
<style>
/* ── Global layout ── */
.main .block-container { padding: 1.5rem 2rem 2rem; max-width: 100%; }
section[data-testid="stSidebar"] > div { padding-top: 0.5rem; }

/* ── Sidebar background ── */
[data-testid="stSidebar"] {
    background: linear-gradient(180deg, #0c0e18 0%, #090b12 100%);
    border-right: 1px solid #181c2e;
}

/* ── Activity badges ── */
.badge {
    display: inline-flex; align-items: center; gap: 5px;
    padding: 3px 11px; border-radius: 100px;
    font-size: 0.74rem; font-weight: 500; margin: 2px 2px; white-space: nowrap;
}
.b-search  { background: #0a1a38; color: #60a5fa; border: 1px solid #1e3a6e44; }
.b-dl      { background: #091f14; color: #4ade80; border: 1px solid #16653455; }

/* ── Cost / metadata tag ── */
.cost-tag {
    font-size: 0.71rem; color: #6b7280; background: #111420;
    padding: 2px 9px; border-radius: 6px; display: inline-block;
    margin-top: 8px; border: 1px solid #181c2e;
}

/* ── PDF header bar ── */
.pdf-bar {
    display: flex; align-items: center; justify-content: space-between;
    padding: 9px 14px; background: #111420;
    border: 1px solid #181c2e; border-radius: 10px 10px 0 0;
}

/* ── Welcome card ── */
.welcome {
    background: linear-gradient(135deg, #111420 0%, #0c0e18 100%);
    border: 1px solid #181c2e; border-radius: 16px;
    padding: 2.5rem 2rem; text-align: center;
    margin: 3rem auto; max-width: 560px;
}
.eg-grid {
    display: grid; grid-template-columns: 1fr 1fr; gap: 8px;
    margin-top: 1.5rem; text-align: left;
}
.eg-card {
    background: #181c2e; padding: 10px 12px; border-radius: 8px;
    font-size: 0.79rem; color: #94a3b8; border: 1px solid #20263c;
}

/* ── Pulsing dot for live tool calls ── */
@keyframes pulse-dot { 0%,100%{opacity:1} 50%{opacity:0.25} }
.live { animation: pulse-dot 1.1s ease-in-out infinite; }

/* ── Folder tree header ── */
.tree-hdr {
    font-size: 0.68rem; font-weight: 700; color: #3b4166;
    text-transform: uppercase; letter-spacing: 0.09em;
    padding: 0 0 8px;
}
.tree-ts { font-size: 0.69rem; color: #3b4166; margin-bottom: 4px; }

/* ── Metric cards ── */
div[data-testid="metric-container"] {
    background: #111420; border: 1px solid #181c2e;
    border-radius: 8px; padding: 10px 12px;
}

/* ── Expander header ── */
[data-testid="stExpander"] summary {
    font-size: 0.82rem !important; font-weight: 500 !important;
}
</style>
"""


# ─────────────────────────────────────────────────────────────
# Main application
# ─────────────────────────────────────────────────────────────

def main() -> None:
    st.set_page_config(
        page_title="Research Agent",
        page_icon="🔬",
        layout="wide",
        initial_sidebar_state="expanded",
    )
    st.markdown(_CSS, unsafe_allow_html=True)

    # ── Session state defaults ────────────────────────────────────────────
    _defaults: dict[str, Any] = {
        "messages":     [],     # list of {role, content, tool_calls, cost, dur}
        "selected_pdf": None,   # Path | None
        "show_pdf":     False,  # bool
    }
    for k, v in _defaults.items():
        if k not in st.session_state:
            st.session_state[k] = v

    # ── Sidebar ───────────────────────────────────────────────────────────
    with st.sidebar:

        # Branding header
        st.markdown(
            """
            <div style="padding:12px 2px 10px;">
              <div style="font-size:1.1rem;font-weight:700;color:#e2e8f0;
                          letter-spacing:-0.01em;">🔬 Research Agent</div>
              <div style="font-size:0.69rem;color:#3b4166;margin-top:3px;">
                Claude · Tavily · Streamlit
              </div>
            </div>
            """,
            unsafe_allow_html=True,
        )

        # API key status
        c1, c2 = st.columns(2)
        for col, name, key in ((c1, "Anthropic", ANTHROPIC_KEY), (c2, "Tavily", TAVILY_KEY)):
            ok    = bool(key)
            color = "#4ade80" if ok else "#f87171"
            icon  = "✅" if ok else "❌"
            with col:
                st.markdown(
                    f'<div style="font-size:0.74rem;color:{color};">'
                    f'{icon} {name}</div>',
                    unsafe_allow_html=True,
                )

        st.divider()

        # ── Paper folder tree ──────────────────────────────────────────
        st.markdown('<div class="tree-hdr">📁 Downloaded Papers</div>', unsafe_allow_html=True)
        tree = get_paper_tree()

        if not tree:
            st.caption("No papers yet — start a search to download papers.")
        else:
            first_key = next(iter(tree))
            for folder_key, pdfs in tree.items():
                if folder_key == "__legacy__":
                    label, ts = "Legacy Papers", ""
                else:
                    label = nice_label(folder_key)
                    ts    = folder_ts(folder_key)

                with st.expander(
                    f"📂 {label}  ({len(pdfs)})",
                    expanded=(folder_key == first_key),
                ):
                    if ts:
                        st.markdown(
                            f'<div class="tree-ts">🕐 {ts}</div>',
                            unsafe_allow_html=True,
                        )
                    for pdf in pdfs:
                        size_kb = pdf.stat().st_size / 1024
                        short   = (pdf.name[:25] + "…") if len(pdf.name) > 26 else pdf.name
                        col_a, col_b = st.columns([5, 2])
                        with col_a:
                            if st.button(
                                f"📄 {short}",
                                key=f"pdf_btn_{pdf}",
                                use_container_width=True,
                            ):
                                st.session_state.selected_pdf = pdf
                                st.session_state.show_pdf     = True
                                st.rerun()
                        with col_b:
                            st.caption(f"{size_kb:.0f} KB")

        st.divider()

        # Stats row
        total_pdfs = sum(1 for _ in PAPERS_DIR.rglob("*.pdf")) if PAPERS_DIR.exists() else 0
        total_qs   = sum(1 for f in PAPERS_DIR.iterdir() if f.is_dir()) if PAPERS_DIR.exists() else 0
        s1, s2 = st.columns(2)
        with s1:
            st.metric("Papers", total_pdfs)
        with s2:
            st.metric("Queries", total_qs)

        st.divider()

        # Action buttons
        if st.button("🗑️  Clear Chat History", use_container_width=True):
            st.session_state.messages = []
            st.rerun()

        if st.session_state.show_pdf:
            if st.button("✕  Close PDF Viewer", use_container_width=True):
                st.session_state.show_pdf     = False
                st.session_state.selected_pdf = None
                st.rerun()

    # ── Main area — dynamic layout ────────────────────────────────────────
    _show_pdf = st.session_state.show_pdf and st.session_state.selected_pdf
    if _show_pdf:
        col_chat, col_pdf = st.columns([3, 2], gap="medium")
    else:
        col_chat = st.container()
        col_pdf  = None

    # ── Chat panel ────────────────────────────────────────────────────────
    with col_chat:

        # Header
        st.markdown(
            """
            <div style="display:flex;align-items:center;gap:12px;
                        padding-bottom:18px;border-bottom:1px solid #181c2e;
                        margin-bottom:22px;">
              <span style="font-size:2rem;">🔬</span>
              <div>
                <div style="font-size:1.25rem;font-weight:700;
                            background:linear-gradient(120deg,#818cf8 0%,#34d399 100%);
                            -webkit-background-clip:text;
                            -webkit-text-fill-color:transparent;">
                  Research Agent
                </div>
                <div style="font-size:0.75rem;color:#3b4166;">
                  Security · Pentesting · Kubernetes · Download papers · Synthesize insights
                </div>
              </div>
            </div>
            """,
            unsafe_allow_html=True,
        )

        # Welcome screen (shown when no messages yet)
        if not st.session_state.messages:
            st.markdown(
                """
                <div class="welcome">
                  <div style="font-size:3.5rem;margin-bottom:14px;">🛡️</div>
                  <div style="font-size:1.05rem;font-weight:600;color:#e2e8f0;
                              margin-bottom:6px;">Start Your Research</div>
                  <div style="font-size:0.82rem;color:#6b7280;line-height:1.65;">
                    Ask any security or Kubernetes question. The agent will search<br>
                    the web, download CVEs, whitepapers, and docs into a dedicated<br>
                    folder, and synthesise all findings for you.
                  </div>
                  <div class="eg-grid">
                    <div class="eg-card">🔴 "Kali Linux pentest techniques 2025"</div>
                    <div class="eg-card">☸️ "Kubernetes RBAC security best practices"</div>
                    <div class="eg-card">🔐 "OWASP Top 10 API vulnerabilities"</div>
                    <div class="eg-card">🚀 "K8s pod security admission policies"</div>
                  </div>
                </div>
                """,
                unsafe_allow_html=True,
            )

        # Render existing conversation
        for msg in st.session_state.messages:
            avatar = "👤" if msg["role"] == "user" else "🔬"
            with st.chat_message(msg["role"], avatar=avatar):
                # Tool-call badges (assistant messages only)
                if msg.get("tool_calls"):
                    badges = ""
                    for tc in msg["tool_calls"]:
                        if tc["type"] == "search":
                            badges += (
                                f'<span class="badge b-search">'
                                f'🔍 {tc["q"]}</span> '
                            )
                        elif tc["type"] == "dl":
                            badges += (
                                f'<span class="badge b-dl">'
                                f'📥 → {tc["folder"]}</span> '
                            )
                    if badges:
                        st.markdown(badges, unsafe_allow_html=True)

                st.markdown(msg["content"])

                # Cost / duration tag
                if msg.get("cost") is not None:
                    st.markdown(
                        f'<span class="cost-tag">'
                        f'💰 ${msg["cost"]:.4f} · ⏱ {msg.get("dur", 0):.1f}s'
                        f'</span>',
                        unsafe_allow_html=True,
                    )

        # Chat input
        ready = bool(ANTHROPIC_KEY and TAVILY_KEY)
        placeholder = (
            "Ask a research question…  e.g. 'Find papers on intermittent fasting'"
            if ready
            else "Set ANTHROPIC_API_KEY and TAVILY_API_KEY to start"
        )
        prompt = st.chat_input(placeholder, disabled=not ready)

        if not ready:
            st.info(
                "**Setup:** Set `ANTHROPIC_API_KEY` and `TAVILY_API_KEY` "
                "environment variables, then restart the app.",
                icon="⚙️",
            )

        # ── Handle new user message ─────────────────────────────────────
        if prompt:
            # Persist user message immediately
            st.session_state.messages.append({"role": "user", "content": prompt})
            with st.chat_message("user", avatar="👤"):
                st.markdown(prompt)

            # Create a dedicated folder for this query
            query_folder = make_query_folder(prompt)

            # Start background agent thread
            evt_q: Queue = Queue()
            thread = threading.Thread(
                target=run_agent,
                args=(prompt, query_folder, evt_q),
                daemon=True,
            )
            thread.start()

            # Stream the agent's response
            with st.chat_message("assistant", avatar="🔬"):
                status_ph = st.empty()   # live tool-call indicator
                text_ph   = st.empty()   # streaming markdown text

                tool_calls: list[dict] = []
                full_text: str         = ""
                cost_usd: float | None = None
                dur_s:    float | None = None
                deadline               = time.time() + 300  # 5-minute timeout

                while True:
                    try:
                        kind, data = evt_q.get(timeout=5)
                    except Empty:
                        # Exit cleanly if thread has died and queue is empty
                        if not thread.is_alive() and evt_q.empty():
                            status_ph.empty()
                            break
                        if time.time() > deadline:
                            status_ph.warning("⏱ Response timed out. Please try again.")
                            break
                        continue

                    if kind == "done":
                        status_ph.empty()
                        break

                    elif kind == "err":
                        status_ph.error(f"Agent error: {data}")
                        break

                    elif kind == "msg":
                        msg = data

                        if isinstance(msg, AssistantMessage):
                            for block in msg.content:

                                if isinstance(block, ToolUseBlock):
                                    if block.name == "tavily_search":
                                        q_str = block.input.get("query", "")
                                        tool_calls.append({"type": "search", "q": q_str})
                                        status_ph.markdown(
                                            f'<span class="badge b-search">'
                                            f'<span class="live" '
                                            f'style="width:6px;height:6px;border-radius:50%;'
                                            f'background:#60a5fa;display:inline-block;'
                                            f'margin-right:4px;"></span>'
                                            f'🔍 Searching: <em>{q_str}</em></span>',
                                            unsafe_allow_html=True,
                                        )

                                    elif block.name == "download_pdfs":
                                        tf      = block.input.get("target_folder", str(query_folder))
                                        f_label = Path(tf).name
                                        tool_calls.append({"type": "dl", "folder": f_label})
                                        status_ph.markdown(
                                            f'<span class="badge b-dl">'
                                            f'<span class="live" '
                                            f'style="width:6px;height:6px;border-radius:50%;'
                                            f'background:#4ade80;display:inline-block;'
                                            f'margin-right:4px;"></span>'
                                            f'📥 Downloading PDFs → {f_label}</span>',
                                            unsafe_allow_html=True,
                                        )

                                elif isinstance(block, TextBlock):
                                    full_text += block.text
                                    text_ph.markdown(full_text)

                        elif isinstance(msg, ResultMessage):
                            if msg.total_cost_usd is not None:
                                cost_usd = msg.total_cost_usd
                                dur_s    = msg.duration_ms / 1000

                # Persist cost tag after streaming ends
                if cost_usd is not None:
                    st.markdown(
                        f'<span class="cost-tag">'
                        f'💰 ${cost_usd:.4f} · ⏱ {dur_s:.1f}s'
                        f'</span>',
                        unsafe_allow_html=True,
                    )

            # Save completed assistant message to session state
            st.session_state.messages.append({
                "role":       "assistant",
                "content":    full_text,
                "tool_calls": tool_calls,
                "cost":       cost_usd,
                "dur":        dur_s,
            })

            # Rerun to refresh the sidebar folder tree with the new query folder
            st.rerun()

    # ── PDF viewer panel ──────────────────────────────────────────────────
    if col_pdf is not None:
        with col_pdf:
            pdf      = st.session_state.selected_pdf
            size_kb  = pdf.stat().st_size / 1024

            # Header bar
            st.markdown(
                f'<div class="pdf-bar">'
                f'<span style="font-size:0.84rem;font-weight:500;color:#e2e8f0;">'
                f'📄 {pdf.name}</span>'
                f'<span style="font-size:0.72rem;color:#3b4166;">{size_kb:.0f} KB</span>'
                f'</div>',
                unsafe_allow_html=True,
            )

            # Embedded PDF
            render_pdf(pdf)


if __name__ == "__main__":
    main()
