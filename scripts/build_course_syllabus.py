"""Build data/course_syllabus.json: what each Towards AI course covers.

The helper answers "does course X cover tool Y?" from this file. It holds only
curriculum-level facts (module and lesson titles, which tools and topics a
course covers, and where), never lesson bodies, so it is safe to commit to this
public repository.

Inputs:

1. The public Thinkific course landing pages (module and lesson titles).
2. The public towardsai.com course pages in data/towardsai_com_pages.json.
3. Optional local course material, ``--source OFFER_ID=PATH``: a clone of a
   course repository (code, notebooks, lesson Markdown). It is scanned for
   tool names only; no text from it is written out.
4. Optional private lesson corpus: ``--lessons-jsonl PATH``, or
   ``thinkific/lessons.jsonl`` from the private
   ``towardsai-tutors/ai-tutor-vector-db`` dataset when ``HF_TOKEN`` can read
   it. Also scanned for names only.

What counts as evidence that a course *covers* a tool: a public lesson or
module title naming it, the course page's own description of what you build,
or real use in course code (an import, an install or a dependency). A passing
mention in lesson prose is not enough. A course is described as *not*
mentioning a framework only when its course material (3 or 4) was scanned and
the name appears nowhere, prose included; for other courses the file says
nothing about absent tools and the helper abstains.

Regenerate the committed file:

    gh repo clone towardsai/agentic-ai-engineering-course /tmp/ae -- --depth 1
    gh repo clone towardsai/agent-course-notebooks /tmp/ae-nb -- --depth 1
    gh repo clone towardsai/course-full-stack-ai-engineering /tmp/fs -- --depth 1
    gh repo clone towardsai/ai-tutor-rag-system /tmp/fs-nb -- --depth 1
    gh repo clone towardsai/course-python-primer /tmp/py -- --depth 1
    uv run python scripts/build_course_syllabus.py \\
        --source agent-engineering=/tmp/ae/lessons \\
        --source agent-engineering=/tmp/ae-nb/notebooks \\
        --source full-stack-ai-engineering=/tmp/fs \\
        --source full-stack-ai-engineering=/tmp/fs-nb/notebooks \\
        --source python-for-ai-engineering=/tmp/py/lessons
"""

from __future__ import annotations

import argparse
import json
import os
import re
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import UTC, datetime
from html import unescape
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

import requests

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OUTPUT = ROOT / "data" / "course_syllabus.json"
COM_CATALOG = ROOT / "data" / "towardsai_com_pages.json"
USER_AGENT = "TowardsAI-Helper-Syllabus/1.0 (+https://towardsai.com)"
DATASET_URL = (
    "https://huggingface.co/datasets/towardsai-tutors/ai-tutor-vector-db/"
    "resolve/main/thinkific/lessons.jsonl"
)
MAX_SPAN_CHARS = 320
TARGET_CHUNK_CHARS = 1_500
MAX_REFS = 3


@dataclass(frozen=True)
class Course:
    offer_id: str
    name: str
    page_url: str
    curriculum_url: str
    dataset_sources: tuple[str, ...] = ()
    # Whether the course page describes the syllabus closely enough to claim
    # topics from it (some pages only carry marketing copy).
    page_topics: bool = True

    @property
    def citation_url(self) -> str:
        return f"{self.page_url}#curriculum"


COURSES = (
    Course(
        "agent-engineering",
        "Agent Engineering",
        "https://towardsai.com/academy/agent-engineering/",
        "https://academy.towardsai.net/courses/agent-engineering",
        ("agentic_ai_engineering", "agent_engineering"),
    ),
    Course(
        "full-stack-ai-engineering",
        "Full Stack AI Engineering",
        "https://towardsai.com/academy/full-stack-ai-engineering/",
        "https://academy.towardsai.net/courses/beginner-to-advanced-llm-dev",
        ("full_stack_ai_engineering", "beginner_to_advanced_llm_dev"),
    ),
    Course(
        "llm-primer",
        "10-Hour LLM Fundamentals",
        "https://towardsai.com/academy/llm-primer/",
        "https://academy.towardsai.net/courses/llm-primer",
        ("llm_primer",),
    ),
    Course(
        "python-for-ai-engineering",
        "Beginner Python for AI Engineering",
        "https://towardsai.com/academy/python-for-ai-engineering/",
        "https://academy.towardsai.net/courses/python-for-genai",
        ("python_for_genai", "python_primer"),
        page_topics=False,
    ),
    Course(
        "ai-for-work",
        "Master AI for Work",
        "https://towardsai.com/academy/ai-for-work/",
        "https://academy.towardsai.net/courses/ai-business-professionals",
        ("ai_business_professionals", "ai_for_work"),
        page_topics=False,
    ),
)


@dataclass(frozen=True)
class Item:
    kind: str  # tool | topic
    text: str  # case-insensitive pattern for titles, page text and prose
    packages: str = ""  # pattern for imported modules and installed packages


# Package patterns are matched against a dotted module path or a package name
# (dashes folded to underscores), anchored at the start.
WATCHLIST: dict[str, Item] = {
    # Agent and LLM frameworks
    "LangChain": Item("tool", r"\blangchain\b", r"langchain(?:_|\.|$)"),
    "LangGraph": Item("tool", r"\blanggraph\b", r"langgraph(?:_|\.|$)"),
    "LlamaIndex": Item("tool", r"\bllama[-_ ]?index\b", r"llama_index(?:_|\.|$)"),
    "LlamaParse": Item("tool", r"\bllama[-_ ]?parse\b", r"llama_parse(?:\.|$)"),
    "CrewAI": Item("tool", r"\bcrew[-_ ]?ai\b", r"crewai(?:_|\.|$)"),
    "AutoGen": Item("tool", r"\bautogen\b", r"(?:autogen|pyautogen)(?:_|\.|$)"),
    "DSPy": Item("tool", r"\bdspy\b", r"dspy(?:_|\.|$)"),
    "smolagents": Item("tool", r"\bsmolagents\b", r"smolagents(?:\.|$)"),
    "Haystack": Item("tool", r"\bhaystack\b", r"haystack(?:_|\.|$)"),
    "Semantic Kernel": Item("tool", r"\bsemantic[-_ ]kernel\b", r"semantic_kernel(?:\.|$)"),
    "PydanticAI": Item("tool", r"\bpydantic[-_ ]?ai\b", r"pydantic_ai(?:_|\.|$)"),
    "OpenAI Agents SDK": Item("tool", r"\bopenai[-_ ]agents\b|\bagents sdk\b", r"openai_agents(?:\.|$)"),
    "OpenAI Assistants API": Item("tool", r"\bopenai assistants?\b|\bassistants api\b"),
    "MCP": Item("tool", r"\bmodel context protocol\b|\bmcp\b", r"(?:mcp|fastmcp)(?:\.|$)"),
    "FastMCP": Item("tool", r"\bfastmcp\b", r"fastmcp(?:\.|$)"),
    "Pydantic": Item("tool", r"\bpydantic\b(?![-_ ]?ai)", r"pydantic(?:_settings)?(?:\.|$)"),
    # Model APIs and providers
    "the OpenAI API": Item("tool", r"\bopenai api\b|\bopenai(?:'s)? (?:gpt|structured|code interpreter)", r"openai(?:\.|$)"),
    "the Anthropic Claude API": Item("tool", r"\banthropic\b", r"anthropic(?:\.|$)"),
    "the Google Gemini API": Item("tool", r"\bgemini api\b", r"(?:google\.genai|google\.generativeai|google_genai|google_generativeai|langchain_google_genai)(?:\.|$)"),
    "Hugging Face": Item("tool", r"\bhugging ?face\b", r"huggingface_hub(?:\.|$)"),
    "Ollama": Item("tool", r"\bollama\b", r"ollama(?:\.|$)"),
    "Together AI": Item("tool", r"\btogether\.ai\b|\btogether ai\b", r"together(?:\.|$)"),
    "Perplexity": Item("tool", r"\bperplexity\b", r"langchain_perplexity(?:\.|$)"),
    "Cohere": Item("tool", r"\bcohere\b", r"cohere(?:\.|$)"),
    "DeepSeek": Item("tool", r"\bdeepseek\b"),
    # Data, retrieval and memory
    "ChromaDB": Item("tool", r"\bchroma(?:db)?\b", r"chromadb(?:\.|$)"),
    "Qdrant": Item("tool", r"\bqdrant\b", r"qdrant_client(?:\.|$)"),
    "Pinecone": Item("tool", r"\bpinecone\b", r"pinecone(?:\.|$)"),
    "FAISS": Item("tool", r"\bfaiss\b", r"faiss(?:_cpu)?(?:\.|$)"),
    "Weaviate": Item("tool", r"\bweaviate\b", r"weaviate(?:\.|$)"),
    "mem0": Item("tool", r"\bmem0\b", r"(?:mem0|mem0ai)(?:\.|$)"),
    "Firecrawl": Item("tool", r"\bfirecrawl\b", r"(?:firecrawl|firecrawl_py)(?:\.|$)"),
    "Tavily": Item("tool", r"\btavily\b", r"(?:tavily|tavily_python)(?:\.|$)"),
    "gitingest": Item("tool", r"\bgitingest\b", r"gitingest(?:\.|$)"),
    # Evaluation and observability
    "Opik": Item("tool", r"\bopik\b", r"opik(?:\.|$)"),
    "LangSmith": Item("tool", r"\blangsmith\b", r"langsmith(?:\.|$)"),
    "Langfuse": Item("tool", r"\blangfuse\b", r"langfuse(?:\.|$)"),
    "Arize Phoenix": Item("tool", r"\barize\b|\bphoenix\b", r"(?:phoenix|arize_phoenix)(?:\.|$)"),
    "RAGAS": Item("tool", r"\bragas\b", r"ragas(?:\.|$)"),
    # Apps and deployment
    "Gradio": Item("tool", r"\bgradio\b", r"gradio(?:\.|$)"),
    "Streamlit": Item("tool", r"\bstreamlit\b", r"streamlit(?:\.|$)"),
    "FastAPI": Item("tool", r"\bfastapi\b", r"fastapi(?:\.|$)"),
    "Docker": Item("tool", r"\bdocker\b"),
    "GitHub Actions": Item("tool", r"\bgithub actions\b"),
    "Google Cloud (GCP)": Item("tool", r"\bgcp\b|\bgoogle cloud\b|\bcloud run\b", r"google\.cloud(?:\.|$)"),
    "Descope": Item("tool", r"\bdescope\b", r"fastmcp\.server\.auth\.providers\.descope(?:\.|$)"),
    # Fine-tuning and model optimisation
    "LoRA and QLoRA": Item("tool", r"\bq?lora\b"),
    "Unsloth": Item("tool", r"\bunsloth\b", r"unsloth(?:\.|$)"),
    "vLLM": Item("tool", r"\bvllm\b", r"vllm(?:\.|$)"),
    "PyTorch": Item("tool", r"\bpytorch\b", r"torch(?:\.|$)"),
    "Hugging Face Transformers": Item("tool", r"\bhugging ?face transformers\b", r"transformers(?:\.|$)"),
    # AI coding and no-code tools
    "ChatGPT": Item("tool", r"\bchatgpt\b"),
    "Claude": Item("tool", r"\bclaude\b(?! code)"),
    "Gemini": Item("tool", r"\bgemini\b"),
    "Claude Code": Item("tool", r"\bclaude code\b"),
    "Cursor": Item("tool", r"\bcursor\b"),
    "GitHub Copilot": Item("tool", r"\bcopilot\b(?! studio)"),
    "Copilot Studio": Item("tool", r"\bcopilot studio\b"),
    "NotebookLM": Item("tool", r"\bnotebooklm\b"),
    "Custom GPTs": Item("tool", r"\bcustom gpts?\b|\bbuild an openai gpt\b"),
    "n8n": Item("tool", r"\bn8n\b"),
    "Zapier": Item("tool", r"\bzapier\b"),
    # Topics (titles and course pages only)
    "RAG": Item("topic", r"\brag\b|retrieval[- ]augmented"),
    "agentic RAG": Item("topic", r"\bagentic rag\b"),
    "GraphRAG": Item("topic", r"\bgraph ?rag\b|\bknowledge graphs?\b"),
    "fine-tuning": Item("topic", r"\bfine[- ]?tun(?:e|ed|ing)\b"),
    "prompt engineering": Item("topic", r"\bprompt(?:ing| engineering)\b"),
    "prompt injection": Item("topic", r"\bprompt injection\b|\bprompt hacking\b"),
    "context engineering": Item("topic", r"\bcontext engineering\b"),
    "structured outputs": Item("topic", r"\bstructured (?:json )?outputs?\b"),
    "function calling and tool use": Item("topic", r"\bfunction calling\b|\btool (?:use|calling)\b|^lesson \d+: tools$"),
    "AI agents": Item("topic", r"\bagents?\b|\bagentic\b"),
    "multi-agent systems": Item("topic", r"\bmulti-?agent\b"),
    "ReAct": Item("topic", r"\breact\b"),
    "agent memory": Item("topic", r"\bmemory\b"),
    "embeddings": Item("topic", r"\bembeddings?\b|\bembedding models?\b"),
    "vector databases": Item("topic", r"\bvector (?:db|database|store)s?\b"),
    "reranking": Item("topic", r"\bre-?rank(?:ing|er)?\b"),
    "hybrid search": Item("topic", r"\bhybrid search\b"),
    "evaluation": Item("topic", r"\bevals?\b|\bevaluat(?:e|ing|ion|ions)\b|\bllm[- ]as[- ]a[- ]judge\b"),
    "observability": Item("topic", r"\bobservability\b|\btracing\b"),
    "human-in-the-loop": Item("topic", r"\bhuman[- ]in[- ]the[- ]loop\b"),
    "multimodal AI": Item("topic", r"\bmultimodal\b|\bmulti-modal\b"),
    "deployment": Item("topic", r"\bdeploy(?:ment|ing)?\b"),
    "CI/CD": Item("topic", r"\bci/cd\b|\bcontinuous (?:integration|deployment)\b"),
    "quantization": Item("topic", r"\bquantiz(?:ation|ed)\b"),
    "distillation": Item("topic", r"\bdistillation\b"),
    "guardrails": Item("topic", r"\bguardrails?\b"),
    "reasoning models": Item("topic", r"\breasoning (?:language )?models?\b"),
    "web scraping": Item("topic", r"\bscraping\b|\bcrawl(?:ing)?\b"),
    "Python": Item("topic", r"\bpython\b"),
}

# Frameworks visitors ask about by name. When a course's material was scanned
# and one of these never appears anywhere, the syllabus says so explicitly.
ABSENCE_WATCHLIST = (
    "LangChain",
    "LangGraph",
    "LlamaIndex",
    "CrewAI",
    "AutoGen",
    "DSPy",
    "smolagents",
    "Haystack",
    "Semantic Kernel",
    "PydanticAI",
    "OpenAI Agents SDK",
    "Qdrant",
    "Pinecone",
    "Weaviate",
    "LangSmith",
    "Langfuse",
    "Streamlit",
    "n8n",
)

# Hand-written context for the questions visitors actually ask. A note is kept
# only while the scan still finds every tool it names, so it cannot outlive the
# course material it describes. Evidence is in the comments.
CURATED_NOTES: dict[str, tuple[tuple[tuple[str, ...], str], ...]] = {
    "agent-engineering": (
        # lessons/04, 05, 06 and 08 notebooks import only google.genai and
        # pydantic; the course page: "building the core patterns from scratch".
        (
            ("the Google Gemini API", "Pydantic"),
            (
                "Agent Engineering builds structured outputs, workflow patterns, "
                "tools and the ReAct loop from scratch in Python with the Gemini "
                "API and Pydantic, without an agent framework (Lessons 4, 5, 6 and 8)."
            ),
        ),
        # lessons/11_multimodal imports langchain.agents.create_agent;
        # lessons/writing_workflow imports langchain init_chat_model and tools.
        (
            ("LangChain",),
            (
                "Agent Engineering uses LangChain to build the multimodal ReAct "
                "agent in Lesson 11 and for chat-model and tool abstractions in "
                "the writing workflow."
            ),
        ),
        # lessons/writing_workflow imports langgraph.func; the Lesson 23
        # notebook glues the workflow into LangGraph; the course page lists
        # "LangGraph Workflows - production pipeline orchestration".
        (
            ("LangGraph",),
            (
                "Agent Engineering orchestrates its writing workflow with LangGraph "
                "workflows, starting in Lesson 23."
            ),
        ),
    ),
}

TOPIC_SOURCES = frozenset({"title", "page"})
STRONG_SOURCES = frozenset({"title", "page", "code"})
SKIP_LESSON_RE = re.compile(
    r"^(?:quick )?quiz\b|^share your success|^ai tutor\b|^capstone project dropbox$",
    re.IGNORECASE,
)
# Page blocks that describe other courses, people or reviews, not this course.
PAGE_NOISE_HEADING_RE = re.compile(
    r"^(?:faq|who (?:this|is this) course is for|brought to you by|careers built|"
    r"what students are saying|industry leaders|what this certification|"
    r"serious about learning|risk-free|paul iusztin|louis-fran)",
    re.IGNORECASE,
)
SCAN_SUFFIXES = frozenset(
    {".py", ".ipynb", ".md", ".toml", ".txt", ".cfg", ".yml", ".yaml"}
)
SKIP_DIRS = frozenset(
    {".git", ".venv", "node_modules", "__pycache__", "data", "inputs", ".ipynb_checkpoints"}
)
FENCE_RE = re.compile(r"```[\w+-]*\n(.*?)```", re.DOTALL)
IMPORT_RE = re.compile(r"^\s*(?:from\s+([\w.]+)\s+import\b|import\s+([\w.]+))", re.MULTILINE)
DEPENDENCY_RE = re.compile(
    r"^\s*[\"']?([A-Za-z][\w.-]*)(?:\[[\w,-]+\])?\s*(?:[<>=~!]=?|[\"'],?\s*$)",
    re.MULTILINE,
)


def _clean(text: str) -> str:
    return re.sub(r"\s+", " ", unescape(text)).strip()


def _normal_title(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", value.casefold()).strip()


TEXT_PATTERNS = {
    name: re.compile(item.text, re.IGNORECASE | re.MULTILINE)
    for name, item in WATCHLIST.items()
}
PACKAGE_PATTERNS = {
    name: re.compile(item.packages, re.IGNORECASE)
    for name, item in WATCHLIST.items()
    if item.packages
}


# --------------------------------------------------------------------------
# Public curriculum


class _CurriculumParser(HTMLParser):
    """Collect Thinkific ``course-curriculum`` chapter and lesson titles."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.modules: list[dict[str, Any]] = []
        self._capture: str | None = None
        self._depth = 0
        self._skip_depth = 0
        self._buffer: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        classes = set((dict(attrs).get("class") or "").split())
        if self._capture:
            self._depth += 1
            if not self._skip_depth and "course-curriculum__chapter-lesson--free" in classes:
                self._skip_depth = self._depth
            return
        if "course-curriculum__chapter-title" in classes:
            self._capture, self._depth, self._buffer = "module", 1, []
        elif "course-curriculum__lesson-title" in classes:
            self._capture, self._depth, self._buffer = "lesson", 1, []

    def handle_endtag(self, tag: str) -> None:
        if not self._capture:
            return
        if self._skip_depth == self._depth:
            self._skip_depth = 0
        self._depth -= 1
        if self._depth > 0:
            return
        text = _clean("".join(self._buffer))
        if self._capture == "module" and text:
            self.modules.append({"title": text, "lessons": []})
        elif self._capture == "lesson" and text and self.modules:
            self.modules[-1]["lessons"].append(text)
        self._capture = None

    def handle_data(self, data: str) -> None:
        if self._capture and not self._skip_depth:
            self._buffer.append(data)


def parse_curriculum(html: str) -> list[dict[str, Any]]:
    parser = _CurriculumParser()
    parser.feed(html)
    modules = []
    for module in parser.modules:
        lessons = [
            lesson for lesson in module["lessons"] if not SKIP_LESSON_RE.search(lesson)
        ]
        if lessons:
            modules.append({"title": module["title"], "lessons": lessons})
    return modules


def fetch_curriculum(url: str) -> list[dict[str, Any]]:
    response = requests.get(url, headers={"User-Agent": USER_AGENT}, timeout=30)
    response.raise_for_status()
    modules = parse_curriculum(response.text)
    if not modules:
        raise RuntimeError(f"No curriculum found on {url}")
    return modules


def course_page_text(course: Course) -> str:
    """Return the course page's own description of the course, minus noise."""

    try:
        payload = json.loads(COM_CATALOG.read_text())
    except (OSError, json.JSONDecodeError):
        return ""
    for page in payload.get("pages", []):
        if page.get("url") != course.page_url:
            continue
        blocks = str(page.get("text", "")).split("\n\n")
        kept = [
            block
            for block in blocks
            if not PAGE_NOISE_HEADING_RE.search(block.strip().splitlines()[0] if block.strip() else "")
            and not re.match(r"\s*course curriculum\b", block, re.IGNORECASE)
        ]
        return "\n\n".join(kept)
    return ""


# --------------------------------------------------------------------------
# Course material (scanned for names only; nothing from it is written out)


@dataclass
class Hit:
    ref: str  # display reference: a public lesson/module title, or ""
    source: str  # title | page | code | text
    count: int = 1


@dataclass
class Evidence:
    hits: dict[str, list[Hit]] = field(default_factory=lambda: defaultdict(list))
    scanned: list[str] = field(default_factory=list)

    def add(self, name: str, ref: str, source: str, count: int = 1) -> None:
        self.hits[name].append(Hit(ref, source, count))


def display_title(title: str) -> str:
    """Render a lesson title so it cannot split a syllabus sentence in two.

    The grounding validator requires every quoted span to be exactly one
    sentence, and titles such as "MCP vs. Skills vs. CLI" or "What is RAG? RAG
    101" would otherwise read as two.
    """

    title = re.sub(r"\bvs\.(?=\s)", "vs", title.strip()).rstrip(".")
    title = re.sub(r"\.([\"')\]]*)\s+(?=[A-Z0-9])", r"\1: ", title)
    return re.sub(r"([!?][\"')\]]*)\s+(?=[A-Z0-9])", r"\1 – ", title)


def _lesson_ref(title: str) -> str:
    return f"the lesson “{display_title(title)}”"


def _module_ref(title: str) -> str:
    return f"the module “{display_title(title)}”"


def _lesson_number_map(modules: list[dict[str, Any]]) -> dict[int, str]:
    result: dict[int, str] = {}
    for module in modules:
        for lesson in module["lessons"]:
            match = re.match(r"lesson\s+(\d+)\b", lesson, re.IGNORECASE)
            if match and int(match.group(1)) not in result:
                result[int(match.group(1))] = lesson
    return result


def _attribute(relative: Path, numbers: dict[int, str], mapped: dict[str, str]) -> str:
    title = mapped.get(relative.as_posix())
    if not title:
        for part in relative.parts:
            match = re.match(r"^(?:lesson[_-]?)?(\d{1,2})(?:[_-]|$)", part, re.IGNORECASE)
            if match and int(match.group(1)) in numbers:
                title = numbers[int(match.group(1))]
                break
    return _lesson_ref(title) if title else ""


def _course_content_map(root: Path, public_titles: set[str]) -> dict[str, str]:
    """Map lesson files to public titles through an optional course-content.yml."""

    manifest = root / "course-content.yml"
    if not manifest.is_file():
        return {}
    result: dict[str, str] = {}
    title = ""
    for line in manifest.read_text(errors="ignore").splitlines():
        title_match = re.match(r'\s*platform_title:\s*"?(.*?)"?\s*$', line)
        if title_match:
            title = _clean(title_match.group(1))
            continue
        path_match = re.match(r'\s*-\s*path:\s*"?(.*?)"?\s*$', line)
        if path_match and _normal_title(title) in public_titles:
            result[path_match.group(1)] = title
    return result


def split_code_and_prose(path: Path, raw: str) -> tuple[str, str]:
    if path.suffix == ".ipynb":
        try:
            notebook = json.loads(raw)
        except json.JSONDecodeError:
            return "", ""
        code, prose = [], []
        for cell in notebook.get("cells", []):
            source = "".join(cell.get("source", []))
            (code if cell.get("cell_type") == "code" else prose).append(source)
        prose_text = "\n".join(prose)
        code.extend(FENCE_RE.findall(prose_text))
        return "\n".join(code), prose_text
    if path.suffix == ".md":
        return "\n".join(FENCE_RE.findall(raw)), raw
    return raw, ""


def used_packages(code: str, *, dependency_file: bool = False) -> list[str]:
    """Return imported modules and declared dependencies.

    Install lines are ignored: notebooks often install packages they never use.
    """

    names = [
        (match.group(1) or match.group(2)) for match in IMPORT_RE.finditer(code)
    ]
    if dependency_file:
        names.extend(match.group(1) for match in DEPENDENCY_RE.finditer(code))
    cleaned = []
    for name in names:
        name = re.split(r"[<>=~!\[]", name.strip("\"'"), maxsplit=1)[0]
        if name:
            cleaned.append(name.replace("-", "_").casefold())
    return cleaned


def scan_text(
    evidence: Evidence, ref: str, code: str, prose: str, *, dependency_file: bool = False
) -> None:
    packages = used_packages(code, dependency_file=dependency_file)
    for name, pattern in PACKAGE_PATTERNS.items():
        count = sum(1 for package in packages if pattern.match(package))
        if count:
            evidence.add(name, ref, "code", count)
    searchable = f"{prose}\n{code}"
    for name, item in WATCHLIST.items():
        if item.kind == "tool":
            count = len(TEXT_PATTERNS[name].findall(searchable))
            if count:
                evidence.add(name, ref, "text", count)


def scan_directory(root: Path, modules: list[dict[str, Any]], evidence: Evidence) -> None:
    public_titles = {
        _normal_title(lesson) for module in modules for lesson in module["lessons"]
    }
    numbers = _lesson_number_map(modules)
    mapped = _course_content_map(root, public_titles)
    for path in sorted(root.rglob("*")):
        relative = path.relative_to(root)
        if not path.is_file() or any(part in SKIP_DIRS for part in relative.parts):
            continue
        if path.suffix not in SCAN_SUFFIXES:
            continue
        if mapped and relative.as_posix() not in mapped:
            # With a manifest, only files mapped to a live lesson count; the
            # rest of such a repository holds drafts and other trainings.
            continue
        if path.suffix in {".txt", ".cfg", ".yml", ".yaml", ".toml"} and not re.search(
            r"requirements|pyproject|setup", path.name
        ):
            continue
        code, prose = split_code_and_prose(path, path.read_text(errors="ignore"))
        scan_text(
            evidence,
            _attribute(relative, numbers, mapped),
            code,
            prose,
            dependency_file=path.suffix in {".txt", ".toml", ".cfg"},
        )
    evidence.scanned.append(_source_label(root))


def _source_label(root: Path) -> str:
    """Name a scanned directory by its GitHub repository, never a local path."""

    for parent in (root, *root.parents):
        config = parent / ".git" / "config"
        if config.is_file():
            match = re.search(
                r"url\s*=\s*\S*github\.com[:/]([\w.-]+/[\w.-]+?)(?:\.git)?\s*$",
                config.read_text(errors="ignore"),
                re.MULTILINE,
            )
            repo = match.group(1) if match else parent.name
            inner = root.relative_to(parent).as_posix()
            return f"github.com/{repo}" + ("" if inner == "." else f"/{inner}")
    return root.name


def load_lessons_jsonl(path: str | None) -> list[dict[str, Any]]:
    if path:
        text = Path(path).read_text()
    else:
        token = os.getenv("HF_TOKEN", "").strip()
        if not token:
            print("HF_TOKEN not set: private lesson corpus not read.")
            return []
        response = requests.get(
            DATASET_URL,
            headers={"Authorization": f"Bearer {token}", "User-Agent": USER_AGENT},
            timeout=60,
        )
        if response.status_code in {401, 403, 404}:
            print(f"Private lesson corpus not readable (HTTP {response.status_code}).")
            return []
        response.raise_for_status()
        text = response.text
    rows = []
    for line in text.splitlines():
        if line.strip():
            row = json.loads(line)
            if isinstance(row, dict) and row.get("published", True):
                rows.append(row)
    return rows


def scan_lesson_rows(
    course: Course,
    rows: list[dict[str, Any]],
    modules: list[dict[str, Any]],
    evidence: Evidence,
) -> None:
    slug = course.curriculum_url.rstrip("/").rsplit("/", 1)[-1]
    titles = {
        _normal_title(lesson): lesson for module in modules for lesson in module["lessons"]
    }
    matched = 0
    for row in rows:
        url = str(row.get("url", ""))
        if str(row.get("source", "")) not in course.dataset_sources and (
            f"/courses/take/{slug}/" not in url
        ):
            continue
        matched += 1
        title = titles.get(_normal_title(str(row.get("title", ""))), "")
        content = str(row.get("content", ""))
        scan_text(
            evidence,
            _lesson_ref(title) if title else "",
            "\n".join(FENCE_RE.findall(content)),
            content,
        )
    if matched:
        evidence.scanned.append("private lesson corpus")


def scan_public(course: Course, modules: list[dict[str, Any]], evidence: Evidence) -> None:
    for module in modules:
        module_names = {
            name for name, pattern in TEXT_PATTERNS.items() if pattern.search(module["title"])
        }
        for name in module_names:
            evidence.add(name, _module_ref(module["title"]), "title")
        for lesson in module["lessons"]:
            for name, pattern in TEXT_PATTERNS.items():
                if pattern.search(lesson):
                    evidence.add(name, _lesson_ref(lesson), "title")
    page_text = course_page_text(course)
    for name, pattern in TEXT_PATTERNS.items():
        count = len(pattern.findall(page_text))
        if count:
            evidence.add(name, "", "page", count)


# --------------------------------------------------------------------------
# Output


def coverage(course: Course, evidence: Evidence) -> list[dict[str, Any]]:
    result = []
    topic_sources = TOPIC_SOURCES if course.page_topics else frozenset({"title"})
    for name, item in WATCHLIST.items():
        allowed = topic_sources if item.kind == "topic" else STRONG_SOURCES
        hits = [hit for hit in evidence.hits.get(name, []) if hit.source in allowed]
        if not hits:
            continue
        scores: dict[str, float] = defaultdict(float)
        for hit in hits:
            if hit.ref:
                weight = 100.0 if hit.source == "title" else 10.0
                if hit.ref.startswith("the module"):
                    weight /= 2
                scores[hit.ref] += weight * max(hit.count, 1)
        refs = sorted(scores, key=lambda ref: -scores[ref])
        result.append(
            {
                "name": name,
                "kind": item.kind,
                "where": refs[:MAX_REFS],
                "in_course_page": any(hit.source == "page" for hit in hits),
                "in_course_code": any(hit.source == "code" for hit in hits),
                "in_titles": any(hit.source == "title" for hit in hits),
            }
        )
    return result


def _join(parts: list[str]) -> str:
    if len(parts) <= 1:
        return "".join(parts)
    return ", ".join(parts[:-1]) + f" and {parts[-1]}"


def coverage_sentence(course: Course, item: dict[str, Any]) -> str:
    name = item["name"]
    refs = list(item["where"])
    while refs:
        sentence = f"{course.name} covers {name} in {_join(refs)}."
        if len(sentence) <= MAX_SPAN_CHARS:
            return sentence
        refs.pop()
    if item["in_course_code"]:
        return f"{course.name} covers {name} in the course project code."
    return f"{course.name} covers {name}, as described on the course page."


def absence_sentences(course: Course, missing: list[str]) -> list[str]:
    def render(names: list[str]) -> str:
        listed = names[0] if len(names) == 1 else ", ".join(names[:-1]) + f" or {names[-1]}"
        return (
            f"{course.name} does not mention {listed} in its curriculum, "
            "course page or course material."
        )

    sentences: list[str] = []
    group: list[str] = []
    for name in missing:
        if group and len(render([*group, name])) > MAX_SPAN_CHARS:
            sentences.append(render(group))
            group = []
        group.append(name)
    if group:
        sentences.append(render(group))
    return sentences


def passing_sentences(course: Course, names: list[str]) -> list[str]:
    """Frameworks named in lesson text that the course does not build with."""

    def render(group: list[str]) -> str:
        listed = _join(group)
        pronoun = "it" if len(group) == 1 else "them"
        return (
            f"{course.name} mentions {listed} in lesson text but does not use "
            f"{pronoun} in its course code or list {pronoun} in its curriculum."
        )

    sentences: list[str] = []
    group: list[str] = []
    for name in names:
        if group and len(render([*group, name])) > MAX_SPAN_CHARS:
            sentences.append(render(group))
            group = []
        group.append(name)
    if group:
        sentences.append(render(group))
    return sentences


def module_sentences(course: Course, module: dict[str, Any]) -> list[str]:
    prefix = f"{course.name} module “{display_title(module['title'])}” includes "

    def render(lessons: list[str]) -> str:
        return prefix + "; ".join(f"“{display_title(lesson)}”" for lesson in lessons) + "."

    sentences: list[str] = []
    group: list[str] = []
    for lesson in module["lessons"]:
        if group and len(render([*group, lesson])) > MAX_SPAN_CHARS:
            sentences.append(render(group))
            group = []
        group.append(lesson)
    if group:
        sentences.append(render(group))
    return [sentence for sentence in sentences if len(sentence) <= MAX_SPAN_CHARS]


def chunk_sentences(
    course: Course, heading: str, sentences: list[str], key: str
) -> list[dict[str, Any]]:
    chunks: list[dict[str, Any]] = []

    def flush(group: list[str]) -> None:
        chunk_id = f"syllabus-{course.offer_id}-{key}-{len(chunks)}"
        chunks.append(
            {
                "chunk_id": chunk_id,
                "heading": f"{course.name} syllabus: {heading}",
                "text": " ".join(group),
                "evidence_spans": [
                    {"span_id": f"{chunk_id}:span-{index}", "text": text}
                    for index, text in enumerate(group)
                ],
            }
        )

    group: list[str] = []
    for sentence in sentences:
        if group and len(" ".join([*group, sentence])) > TARGET_CHUNK_CHARS:
            flush(group)
            group = []
        group.append(sentence)
    if group:
        flush(group)
    return chunks


def build_course(
    course: Course,
    modules: list[dict[str, Any]],
    sources: list[Path],
    lesson_rows: list[dict[str, Any]],
) -> dict[str, Any]:
    evidence = Evidence()
    scan_public(course, modules, evidence)
    for root in sources:
        scan_directory(root, modules, evidence)
    if lesson_rows:
        scan_lesson_rows(course, lesson_rows, modules, evidence)
    covered = coverage(course, evidence)
    covered_names = {item["name"] for item in covered}
    # Absence claims need the course material itself, not just its outline.
    scanned = bool(evidence.scanned)
    missing = [
        name
        for name in ABSENCE_WATCHLIST
        if scanned and not evidence.hits.get(name)
    ]
    in_passing = [
        name
        for name in ABSENCE_WATCHLIST
        if scanned and evidence.hits.get(name) and name not in covered_names
    ]
    tools = [item for item in covered if item["kind"] == "tool"]
    topics = [item for item in covered if item["kind"] == "topic"]
    notes = [
        text
        for names, text in CURATED_NOTES.get(course.offer_id, ())
        if all(name in covered_names for name in names)
    ]
    module_lines = [line for module in modules for line in module_sentences(course, module)]
    chunks = [
        *chunk_sentences(course, "modules and lessons", module_lines, "modules"),
        *chunk_sentences(
            course,
            "tools, frameworks and libraries",
            notes
            + [coverage_sentence(course, item) for item in tools]
            + passing_sentences(course, in_passing)
            + absence_sentences(course, missing),
            "tools",
        ),
        *chunk_sentences(
            course,
            "topics",
            [coverage_sentence(course, item) for item in topics],
            "topics",
        ),
    ]
    return {
        "offer_id": course.offer_id,
        "name": course.name,
        "url": course.page_url,
        "citation_url": course.citation_url,
        "curriculum_url": course.curriculum_url,
        "material_scanned": evidence.scanned,
        "modules": modules,
        "tools": tools,
        "topics": topics,
        "notes": notes,
        "mentioned_in_passing": in_passing,
        "not_mentioned": missing,
        "chunks": chunks,
    }


def _parse_sources(values: list[str]) -> dict[str, list[Path]]:
    known = {course.offer_id for course in COURSES}
    result: dict[str, list[Path]] = defaultdict(list)
    for value in values:
        offer_id, _, raw_path = value.partition("=")
        path = Path(raw_path).expanduser().resolve()
        if offer_id not in known or not path.is_dir():
            raise SystemExit(f"Invalid --source {value!r}")
        result[offer_id].append(path)
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument(
        "--source",
        action="append",
        default=[],
        metavar="OFFER_ID=PATH",
        help="Local course material to scan for tool names (repeatable).",
    )
    parser.add_argument(
        "--lessons-jsonl",
        help="Local copy of the private thinkific/lessons.jsonl (otherwise HF_TOKEN).",
    )
    args = parser.parse_args()
    sources = _parse_sources(args.source)
    lesson_rows = load_lessons_jsonl(args.lessons_jsonl)
    courses = [
        build_course(
            course,
            fetch_curriculum(course.curriculum_url),
            sources.get(course.offer_id, []),
            lesson_rows,
        )
        for course in COURSES
    ]
    payload = {
        "generated_at": datetime.now(UTC).isoformat(),
        "note": (
            "Curriculum-level facts only: public module and lesson titles plus "
            "tool and topic names. Regenerate with scripts/build_course_syllabus.py."
        ),
        "private_lesson_corpus_read": bool(lesson_rows),
        "courses": courses,
    }
    args.output.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
    for course in courses:
        lessons = sum(len(module["lessons"]) for module in course["modules"])
        print(
            f"{course['offer_id']}: {lessons} lessons, {len(course['tools'])} tools, "
            f"{len(course['topics'])} topics, {len(course['not_mentioned'])} not "
            f"mentioned, scanned {course['material_scanned']}"
        )


if __name__ == "__main__":
    main()
