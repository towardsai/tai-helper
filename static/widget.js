(function () {
  "use strict";

  var script = document.currentScript;
  var apiBase = (
    (script && script.getAttribute("data-api-base")) ||
    window.TOWARDS_AI_HELPER_API_BASE ||
    ""
  ).replace(/\/+$/, "");
  if (!apiBase && script && script.src) {
    try {
      apiBase = new URL(script.src).origin;
    } catch (_error) {
      apiBase = "";
    }
  }
  if (!apiBase) return;

  var contactFormUrl = "https://towardsai.com/academy/contact/#contact";
  var contactLinkMarkdown = "[contact the Towards AI team](" + contactFormUrl + ")";

  // ---------------------------------------------------------------------------
  // "Help me decide" course finder. Runs entirely in the browser: no model call
  // until the visitor has answered and asks a follow-up.
  //
  // EDITING RULES
  // - Facts only from the public course pages (prerequisites, audience, what is
  //   covered). No prices, discounts, counts or dates: those change.
  // - Never recommend Beginner Python (PY) or a bundle that contains it (BNOV,
  //   BALL) unless background is "new" or "nopy". tests/test_widget.py checks it.
  // - Write {{KEY}} in any text to link a course from "courses".
  // - Recommendations are looked up as "<background>:<goal>", then "*:<goal>".
  //   Every background x goal pair must resolve (tested).
  // - Keep this block strict JSON apart from whole-line // comments: the tests
  //   parse it with json.loads.
  // DECIDE_FLOW_START
  var DECIDE_FLOW = {
    // Must equal the forced prompt in data/assistant_notes.json.
    "starter": "I want help deciding which course to take.",
    "intro": "Happy to help you choose. A few quick questions so I can point you to the course that fits you, not just a popular one.",
    "otherLabel": "Something else",
    // Shown in the text box while the finder runs: typed questions get answered.
    "askPlaceholder": "Tap an option, or just tell me about yourself",
    // Typed text during the finder goes to the model; if it cannot reply, this
    // line plus the pre-written recommendation (goal known) or the next missing
    // question as plain text (never buttons) follows.
    "typedFallback": "Thanks, that helps.",
    "questions": [
      {
        "id": "background",
        "summary": "coding background",
        "ask": "**What's your coding background?**",
        "otherPlaceholder": "Describe your coding background in a few words",
        "options": [
          {"id": "new", "label": "New to coding", "match": "new to (coding|programming)|never (coded|programmed)|no coding|non[- ]?coder|not technical|complete beginner|beginner"},
          {"id": "nopy", "label": "Some coding, but not Python", "match": "not (much )?python|no python|javascript|typescript|\\bjava\\b|c\\+\\+|c#|\\bphp\\b|\\bruby\\b|web dev|front[- ]?end"},
          {"id": "python", "label": "Comfortable in Python", "match": "python|data analyst|data scientist"},
          {"id": "dev", "label": "Experienced developer or ML engineer", "match": "(i'?m|i am|im|work as|as) an? (senior |staff |lead )?(ai|ml|machine learning|software|backend|full[- ]?stack|data|llm) (engineer|developer|scientist)|\\b(swe|developer|software engineer|ml engineer|ai engineer|expert|senior|experienced|professional|seasoned)\\b|years of (experience|coding)"}
        ]
      },
      {
        "id": "goal",
        "summary": "main goal",
        "ask": "**What's your main goal?**",
        "otherPlaceholder": "Describe your goal in a few words",
        "options": [
          {"id": "work", "label": "Use AI tools in my job, without coding", "match": "no[- ]?code|without cod|in my (job|work)|at work|productivity"},
          {"id": "apps", "label": "Build LLM apps like RAG and chatbots", "match": "\\brag\\b|chatbot|llm apps?|llm products?"},
          {"id": "agents", "label": "Build AI agents", "match": "\\bagent(s|ic)?\\b"},
          {"id": "career", "label": "Become an AI engineer and switch careers", "match": "becom(e|ing) an? |switch(ing)? (career|to|into)|transition(ing)? (to|into)|move into|career|get hired|land a job"},
          {"id": "company", "label": "Bring AI into my company or team", "match": "my (company|team|employees|org|organization|business)|for (my|our) team"}
        ]
      },
      {
        "id": "learning",
        "summary": "how I like to learn",
        "ask": "**Last one: how do you like to learn?**",
        "otherPlaceholder": "Tell me how you like to learn",
        // Company programmes are scoped with the team, so skip this question.
        "skipWhenGoal": ["company"],
        "options": [
          {"id": "self", "label": "Self-paced course", "match": "self[- ]?paced|on my own|at my own pace"},
          {"id": "mentor", "label": "I want a mentor and feedback", "match": "mentor|feedback|coach|someone to (help|guide)"}
        ]
      }
    ],
    "courses": {
      "AFW": {"name": "Master AI for Work", "url": "https://towardsai.com/academy/ai-for-work/"},
      "PR": {"name": "10-Hour LLM Fundamentals", "url": "https://towardsai.com/academy/llm-primer/"},
      "PY": {"name": "Beginner Python for AI Engineering", "url": "https://towardsai.com/academy/python-for-ai-engineering/"},
      "FS": {"name": "Full Stack AI Engineering", "url": "https://towardsai.com/academy/full-stack-ai-engineering/"},
      "FSPREV": {"name": "free preview", "url": "https://towardsai.com/academy/full-stack-ai-engineering-free-preview/"},
      "AG": {"name": "Agent Engineering", "url": "https://towardsai.com/academy/agent-engineering/"},
      "AGPREV": {"name": "free preview", "url": "https://towardsai.com/academy/agent-engineering-free-preview/"},
      "BNOV": {"name": "From Non-Coder to AI Engineer bundle", "url": "https://towardsai.com/academy/bundles/from-coding-novice-to-advanced-llm-developer/"},
      "BDEV": {"name": "From Developer to Advanced AI Engineer bundle", "url": "https://towardsai.com/academy/bundles/10-hour-crash-course-into-llm-developer-expert/"},
      "BALL": {"name": "Get It All bundle", "url": "https://towardsai.com/academy/bundles/get-it-all/"},
      "ALL": {"name": "all courses and bundles", "url": "https://towardsai.com/academy/bundles/"},
      "MENT": {"name": "Towards AI Mentorship", "url": "https://towardsai.com/academy/mentorship/"},
      "ENT": {"name": "Enterprise AI Enablement", "url": "https://towardsai.com/enterpriseenablement/"},
      "ENTAGT": {"name": "Agentic Developer Conversion", "url": "https://towardsai.com/enterprise/agentic-developer-conversion/"},
      "ENTDEV": {"name": "Software Developer to AI Engineer", "url": "https://towardsai.com/enterprise/software-developer-to-ai-engineer/"}
    },
    "singleHeading": "**Best fit for you:**",
    "routeHeading": "**Your recommended route:**",
    "recommendations": {
      // Use AI at work without coding: the no-code course, whatever the background.
      "*:work": {
        "picks": [{"course": "AFW", "why": "Built for exactly this: practical, no-code AI for professionals (NotebookLM, Deep Research, custom GPTs, agents), with optional role-specific modules so the examples match your job. No technical background needed."}],
        "extra": "Want to understand the technology under the tools? {{PR}} is a video crash course that pairs well with it."
      },
      // Build LLM apps (RAG, chatbots).
      "new:apps": {
        "picks": [
          {"course": "PY", "why": "Start here. You learn Python the modern way, with AI assistants, by building real projects up to a RAG application. No prior coding experience required."},
          {"course": "FS", "why": "Then build real LLM products: prompting, advanced RAG, fine-tuning, agents and deployment. It expects intermediate Python, which step 1 gives you."}
        ],
        "extra": "Prefer one checkout? The {{BNOV}} covers both, plus 10-Hour LLM Fundamentals and the e-book."
      },
      "nopy:apps": {
        "picks": [
          {"course": "PY", "why": "Start here. You already code, so this is a quick way to get fluent in Python for AI work, building real projects up to a RAG application."},
          {"course": "FS", "why": "Then build real LLM products: prompting, advanced RAG, fine-tuning, agents and deployment. It expects intermediate Python, which step 1 gives you."}
        ],
        "extra": "Prefer one checkout? The {{BNOV}} covers both, plus 10-Hour LLM Fundamentals and the e-book."
      },
      "python:apps": {
        "picks": [{"course": "FS", "why": "The flagship course for exactly this: you build a working LLM product with prompting, advanced RAG, fine-tuning, agents and deployment. You have the Python it expects, and no prior AI or LLM experience is needed."}],
        "extra": "There's a {{FSPREV}} if you want to try it first. When you're done, {{AG}} is the advanced follow-on."
      },
      "dev:apps": {
        "picks": [{"course": "FS", "why": "Made for software developers, ML engineers and data scientists moving into an LLM developer role: code-heavy and project-based, covering advanced RAG, fine-tuning, agents and deployment."}],
        "extra": "There's a {{FSPREV}} if you want to try it first. When you're done, {{AG}} is the advanced follow-on."
      },
      // Build AI agents.
      "new:agents": {
        "picks": [{"course": "BALL", "why": "Agents are built in code, so this is the whole route in one checkout: every course, from your first line of Python through Full Stack AI Engineering to Agent Engineering and deployed multi-agent systems."}],
        "extra": "Want to start smaller? The {{BNOV}} takes you from Python to Full Stack AI Engineering, where you build your first agents. Add {{AG}} when you're ready."
      },
      "nopy:agents": {
        "picks": [
          {"course": "BNOV", "why": "Start here: Python for the AI era, then 10-Hour LLM Fundamentals and Full Stack AI Engineering, where you build your first agents."},
          {"course": "AG", "why": "Then specialize: production agents with tools, MCP, multi-agent systems, evaluation and deployment."}
        ],
        "extra": "Prefer one checkout for the whole route? The {{BALL}} includes every course, Agent Engineering included."
      },
      "python:agents": {
        "picks": [
          {"course": "FS", "why": "Start here. Agent Engineering expects you to have built with LLM APIs; this gets you there with prompting, advanced RAG, fine-tuning and your first agents."},
          {"course": "AG", "why": "Then specialize: production agents end to end, with reasoning loops, tools, MCP, multi-agent systems, evaluation and deployment."}
        ],
        "extra": "The {{BDEV}} includes both courses plus 10-Hour LLM Fundamentals and the e-book in one checkout."
      },
      "dev:agents": {
        "picks": [{"course": "AG", "why": "Made for software engineers, data engineers and data scientists moving into AI engineering: design, build, evaluate and deploy production-grade agents, built entirely in Python."}],
        "extra": "It expects you to be comfortable with Python and familiar with LLM APIs (OpenAI or Claude) and basic prompting. If you haven't built with LLMs yet, start with {{FS}}, or take both in the {{BDEV}}. There's also a {{AGPREV}}."
      },
      // Become an AI engineer and switch careers.
      "new:career": {
        "picks": [
          {"course": "BNOV", "why": "Start here. AI engineering means code, and this is the guided road from zero: Beginner Python, 10-Hour LLM Fundamentals with the e-book, then the flagship Full Stack AI Engineering."},
          {"course": "AG", "why": "Then specialize: production agents and multi-agent systems, the advanced skill set on top."}
        ],
        "extra": "Want the whole route in one checkout? The {{BALL}} includes every course, Agent Engineering included."
      },
      "nopy:career": {
        "picks": [
          {"course": "BNOV", "why": "Start here. You already code, so Python goes fast; the bundle then takes you through 10-Hour LLM Fundamentals with the e-book and the flagship Full Stack AI Engineering."},
          {"course": "AG", "why": "Then specialize: production agents and multi-agent systems, the advanced skill set on top."}
        ],
        "extra": "Want the whole route in one checkout? The {{BALL}} includes every course, Agent Engineering included."
      },
      "python:career": {
        "picks": [
          {"course": "FS", "why": "Start here. The flagship AI engineer conversion course: code-heavy and project-based, with prompting, advanced RAG, fine-tuning, agents and deployment, and a reviewed capstone for your portfolio."},
          {"course": "AG", "why": "Then specialize: autonomous agents and multi-agent systems, evaluation, MCP and deployment."}
        ],
        "extra": "The {{BDEV}} includes both courses plus 10-Hour LLM Fundamentals and the e-book in one checkout."
      },
      "dev:career": {
        "picks": [
          {"course": "FS", "why": "Start here. Made for developers and ML engineers moving into an LLM developer role: code-heavy and project-based, with a reviewed capstone for your portfolio."},
          {"course": "AG", "why": "Then specialize: autonomous agents and multi-agent systems, evaluation, MCP and deployment."}
        ],
        "extra": "The {{BDEV}} includes both courses plus 10-Hour LLM Fundamentals and the e-book in one checkout."
      },
      // Bring AI into a company or team: company programmes, not a single course.
      "*:company": {
        "heading": "**For your company, start with one of our team programmes:**",
        "picks": [
          {"course": "ENT", "why": "for teams moving from AI pilots to custom, production-ready deployments."},
          {"course": "ENTAGT", "why": "a one-day bootcamp that makes your developers effective with Claude Code or Codex."},
          {"course": "ENTDEV", "why": "converts your strongest developers into AI engineers who ship production LLM systems."}
        ],
        "extra": "For non-technical colleagues, {{AFW}} is our no-code course for professionals.",
        "closing": "Tell me your team's size, background and what you want AI to do, and I'll point you to the right one. You can also email louis@towardsai.net with those details."
      }
    },
    // Added when the visitor picked "I want a mentor and feedback".
    "mentorNote": "**You want a mentor:** add the {{MENT}}, with senior AI engineers on call for live Q&A, written answers, and project and resume reviews while you take the course.",
    // Shown when the background or goal was typed in ("Something else").
    "fallback": "Thanks, that helps. Here's how our main paths line up, so you can see where you fit:\n- {{AFW}}: no-code AI for professionals, no technical background needed.\n- {{PR}}: a video crash course on how LLMs work and when to use prompting, RAG, fine-tuning or agents.\n- {{FS}}: the flagship, code-heavy course for building LLM products (expects intermediate Python).\n- {{AG}}: production AI agents, for engineers comfortable with Python and LLM APIs.\n- {{PY}}: only if you're new to coding or to Python, as the first step before Full Stack.\n- {{MENT}}: senior AI engineers on call for questions and reviews.",
    "fallbackClosing": "Tell me a bit more below (what you want to build and how much you code) and I'll help you narrow it down.",
    "closing": "Ask me anything below, like what's covered, the prerequisites, or how it compares with another course."
  };
  // DECIDE_FLOW_END
  // ---------------------------------------------------------------------------

  var state = {
    config: null,
    visible: false,
    open: false,
    streaming: false,
    retryUntil: 0,
    retryTimer: null,
    threadId: "",
    messages: [],
    firstMessageSent: false,
    // Starter the visitor picked; sent as selectedPrompt on every follow-up.
    selectedPrompt: "",
    // Course-finder progress while the visitor answers the quick questions.
    flow: null,
    // Compact course-finder turns (starter, profile, draft) kept at the head of
    // every request's history so the model always sees the visitor's answers.
    pinned: [],
    visitorId: visitorId(),
    // Bumped on every reset so a reply from the previous conversation cannot
    // land in the new one if the visitor resets while a request is in flight.
    generation: 0,
  };

  var root = document.createElement("div");
  root.id = "towards-ai-helper-widget";
  var shadow = root.attachShadow({ mode: "open" });
  document.documentElement.appendChild(root);

  // Same sparkle mark as the course tutor, so both assistants read as one family.
  var SPARKLE = "<svg viewBox='0 0 24 24' aria-hidden='true'><path d='M12 3.5c.5 3.9 2.6 6 6.5 6.5-3.9.5-6 2.6-6.5 6.5-.5-3.9-2.6-6-6.5-6.5 3.9-.5 6-2.6 6.5-6.5z' fill='currentColor'/><path d='M18.5 15.5c.2 1.6 1 2.4 2.5 2.5-1.5.2-2.3 1-2.5 2.5-.2-1.5-1-2.3-2.5-2.5 1.5-.1 2.3-.9 2.5-2.5z' fill='currentColor' opacity='.7'/></svg>";
  var ARROW = "<svg viewBox='0 0 24 24' aria-hidden='true'><path d='M5 12h13M13 6l6 6-6 6' fill='none' stroke='currentColor' stroke-width='2.4' stroke-linecap='round' stroke-linejoin='round'/></svg>";

  // Skin matches the course tutor (thinkific-tutor-api static/thinkific-widget.js):
  // indigo palette, Source Sans Pro, gradient launcher and header, soft message area.
  shadow.innerHTML = [
    "<style>",
    ":host{all:initial;--font:'Source Sans Pro','Source Sans 3',Inter,ui-sans-serif,system-ui,-apple-system,BlinkMacSystemFont,'Segoe UI',sans-serif;font-family:var(--font);color:#1f2340;--brand:#3d47a3;--brand-2:#5662d6;--brand-deep:#2a3180;--ink:#1f2340;--muted:#646a86;--line:rgba(61,71,163,.14);--soft:#f4f5fd}",
    "*{box-sizing:border-box}",
    "button{font:inherit}",
    "button:focus-visible{outline:2px solid var(--brand-2);outline-offset:2px}",
    ".wrap{position:fixed;right:16px;bottom:16px;z-index:2147483000}",
    ".bubble{position:relative;height:48px;border:0;border-radius:999px;background:linear-gradient(135deg,var(--brand-2) 0%,var(--brand) 55%,var(--brand-deep) 100%);color:#fff;box-shadow:0 1px 0 rgba(255,255,255,.28) inset,0 10px 28px rgba(61,71,163,.38),0 2px 6px rgba(31,35,64,.18);cursor:pointer;user-select:none;display:flex;align-items:center;gap:10px;padding:0 18px 0 7px;font:600 15px/1 var(--font);letter-spacing:.1px;transition:transform .2s ease,box-shadow .2s ease;animation:rise .45s cubic-bezier(.2,.8,.2,1) both}",
    ".bubble:hover{transform:translateY(-2px);box-shadow:0 1px 0 rgba(255,255,255,.3) inset,0 16px 36px rgba(61,71,163,.45),0 2px 6px rgba(31,35,64,.18)}",
    // One-time attention ring: two pulses shortly after the launcher appears.
    ".bubble::after{content:'';position:absolute;inset:-4px;border-radius:999px;border:2px solid rgba(86,98,214,.45);opacity:0;animation:ring 2.4s ease-out .6s 2}",
    ".bubble-mark{width:34px;height:34px;border-radius:999px;background:rgba(255,255,255,.18);box-shadow:0 0 0 1px rgba(255,255,255,.22) inset;display:flex;align-items:center;justify-content:center}",
    ".bubble-mark svg,.avatar svg,.hello-mark svg{width:18px;height:18px;display:block}",
    ".panel{width:min(416px,calc(100vw - 32px));height:min(650px,calc(100vh - 96px));background:#fbfbff;border:1px solid var(--line);border-radius:20px;box-shadow:0 30px 80px rgba(31,35,64,.22),0 8px 24px rgba(61,71,163,.14);display:flex;flex-direction:column;overflow:hidden;animation:pop .28s cubic-bezier(.2,.8,.2,1) both;transform-origin:bottom right}",
    ".head{min-height:70px;display:flex;align-items:center;justify-content:space-between;gap:10px;padding:0 12px 0 14px;background:linear-gradient(135deg,var(--brand-2) 0%,var(--brand) 60%,var(--brand-deep) 100%);color:#fff}",
    ".brand{min-width:0;flex:1 1 auto;display:flex;align-items:center;gap:11px;overflow:hidden}",
    ".avatar{width:38px;height:38px;flex:0 0 38px;border-radius:12px;background:rgba(255,255,255,.16);box-shadow:0 0 0 1px rgba(255,255,255,.24) inset;display:flex;align-items:center;justify-content:center;color:#fff}",
    ".brand-copy{min-width:0;flex:1 1 auto;overflow:hidden}",
    ".title{font:700 16px/1.2 var(--font);letter-spacing:.1px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;display:flex;align-items:center;gap:7px}",
    ".dot{width:7px;height:7px;flex:0 0 7px;border-radius:999px;background:#7ef0c3;box-shadow:0 0 0 3px rgba(126,240,195,.22)}",
    ".subtitle{font:400 13px/1.25 var(--font);color:rgba(255,255,255,.78);max-width:280px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;margin-top:3px}",
    ".actions{display:flex;align-items:center;gap:6px;flex:0 0 auto}",
    ".iconbtn{width:34px;height:34px;flex:0 0 auto;border:0;border-radius:10px;background:rgba(255,255,255,.14);color:#fff;cursor:pointer;display:flex;align-items:center;justify-content:center;padding:0;transition:background .15s}",
    ".iconbtn:hover{background:rgba(255,255,255,.26)}",
    ".iconbtn svg{width:17px;height:17px;display:block}",
    ".msgs{flex:1;overflow:auto;padding:18px 16px;background:linear-gradient(180deg,#f6f7fe 0%,#fbfbff 140px);display:flex;flex-direction:column;gap:12px;scroll-behavior:smooth}",
    ".msg{max-width:86%;padding:11px 14px;border-radius:16px;font:400 15px/1.5 var(--font);overflow-wrap:anywhere;animation:fade .25s ease both}",
    ".user{align-self:flex-end;background:linear-gradient(135deg,var(--brand-2),var(--brand));color:#fff;border-bottom-right-radius:5px;box-shadow:0 6px 16px rgba(61,71,163,.22)}",
    ".assistant{align-self:flex-start;background:#fff;color:var(--ink);border:1px solid var(--line);border-bottom-left-radius:5px;box-shadow:0 4px 14px rgba(31,35,64,.05)}",
    ".assistant.empty{color:var(--muted);display:flex;align-items:center;gap:4px;min-height:44px}",
    ".assistant.empty i{width:6px;height:6px;border-radius:999px;background:var(--brand-2);opacity:.35;animation:blink 1.2s infinite}",
    ".assistant.empty i:nth-child(2){animation-delay:.15s}",
    ".assistant.empty i:nth-child(3){animation-delay:.3s}",
    ".sources{display:flex;flex-wrap:wrap;gap:6px;margin-top:10px}",
    ".source{font:600 12px/1.2 var(--font);color:var(--brand);background:var(--soft);border:1px solid var(--line);border-radius:999px;padding:5px 9px;text-decoration:none}",
    ".source:hover{border-color:rgba(61,71,163,.32)}",
    ".md{white-space:normal}",
    ".md p{margin:0 0 10px}",
    ".md p:last-child{margin-bottom:0}",
    ".md ol,.md ul{margin:8px 0 10px 20px;padding:0}",
    ".md li{margin:5px 0;padding-left:2px}",
    ".md a{color:var(--brand);text-decoration:underline;text-underline-offset:2px;font-weight:600}",
    ".md code{background:var(--soft);border:1px solid var(--line);border-radius:6px;padding:1px 5px;font:500 12.5px/1.4 ui-monospace,SFMono-Regular,Menlo,monospace}",
    ".md strong{font-weight:700}",
    ".hello{display:flex;flex-direction:column;align-items:flex-start;gap:10px;padding:4px 2px;animation:fade .3s ease both}",
    ".hello-mark{width:42px;height:42px;border-radius:14px;background:linear-gradient(135deg,var(--brand-2),var(--brand));color:#fff;display:flex;align-items:center;justify-content:center;box-shadow:0 8px 20px rgba(61,71,163,.28)}",
    ".hello-title{font:700 17px/1.3 var(--font);color:var(--ink)}",
    ".hello-sub{font:400 14px/1.45 var(--font);color:var(--muted);margin-top:-4px}",
    // The starters are full sentences, so they stack as full-width chips.
    ".prompts{display:flex;flex-direction:column;gap:8px;align-self:stretch;margin-top:4px}",
    ".prompt{display:flex;align-items:center;justify-content:space-between;gap:10px;width:100%;border:1px solid var(--line);background:#fff;color:var(--brand);border-radius:14px;padding:11px 12px 11px 14px;text-align:left;font:600 14px/1.35 var(--font);cursor:pointer;box-shadow:0 2px 8px rgba(31,35,64,.04);transition:background .15s,border-color .15s,transform .15s}",
    ".prompt svg{width:16px;height:16px;flex:0 0 16px;display:block;opacity:.55}",
    ".prompt:hover{background:var(--soft);border-color:rgba(61,71,163,.32);transform:translateY(-1px)}",
    ".prompt:disabled{opacity:.55;cursor:not-allowed;transform:none}",
    // Quick-answer chips for the instant course-finder questions.
    ".choices{display:flex;flex-wrap:wrap;gap:8px;align-self:stretch;animation:fade .25s ease both}",
    ".chip{border:1px solid var(--line);background:#fff;color:var(--brand);border-radius:999px;padding:9px 13px;font:600 13.5px/1.2 var(--font);text-align:left;cursor:pointer;transition:background .15s,border-color .15s,transform .15s}",
    ".chip:hover{background:var(--soft);border-color:rgba(61,71,163,.32);transform:translateY(-1px)}",
    ".chip.other{border-style:dashed;color:var(--muted)}",
    ".chip.on{background:var(--soft);border-color:rgba(61,71,163,.45);color:var(--brand)}",
    ".form{display:flex;align-items:flex-end;gap:8px;margin:0 12px 12px;padding:6px 6px 6px 14px;border:1px solid var(--line);border-radius:16px;background:#fff;box-shadow:0 6px 18px rgba(31,35,64,.06);transition:border-color .15s,box-shadow .15s}",
    ".form:focus-within{border-color:rgba(61,71,163,.45);box-shadow:0 0 0 4px rgba(86,98,214,.12),0 6px 18px rgba(31,35,64,.06)}",
    ".input{flex:1;resize:none;min-height:40px;max-height:116px;border:0;padding:10px 0;font:400 15px/1.35 var(--font);outline:none;background:transparent;color:var(--ink)}",
    ".input::placeholder{color:#9aa0bb}",
    ".send{width:40px;height:40px;flex:0 0 40px;border:0;border-radius:12px;background:linear-gradient(135deg,var(--brand-2),var(--brand));color:#fff;cursor:pointer;display:flex;align-items:center;justify-content:center;box-shadow:0 6px 14px rgba(61,71,163,.3);transition:transform .15s,opacity .15s}",
    ".send:hover{transform:translateY(-1px)}",
    ".send:disabled{opacity:.4;cursor:not-allowed;transform:none;box-shadow:none}",
    ".send svg{width:18px;height:18px;display:block}",
    ".foot{font:400 11.5px/1 var(--font);color:#9aa0bb;text-align:center;margin:10px 0}",
    ".form:not(.hidden)+.foot{margin-top:-4px}",
    ".hidden{display:none!important}",
    "@keyframes rise{from{opacity:0;transform:translateY(12px) scale(.96)}to{opacity:1;transform:none}}",
    "@keyframes pop{from{opacity:0;transform:translateY(10px) scale(.97)}to{opacity:1;transform:none}}",
    "@keyframes fade{from{opacity:0;transform:translateY(4px)}to{opacity:1;transform:none}}",
    "@keyframes ring{0%{opacity:.9;transform:scale(1)}100%{opacity:0;transform:scale(1.25)}}",
    "@keyframes blink{0%,80%,100%{opacity:.25}40%{opacity:.9}}",
    "@media(prefers-reduced-motion:reduce){*,*::after{animation:none!important;transition:none!important}.msgs{scroll-behavior:auto}}",
    "@media(max-width:520px){.wrap{right:12px;bottom:12px}.panel{width:calc(100vw - 24px);height:calc(100vh - 86px)}.subtitle{max-width:210px}.bubble{width:52px;height:52px;padding:0;justify-content:center}.bubble-label{display:none}.bubble-mark{width:52px;height:52px;background:none;box-shadow:none}.bubble-mark svg{width:22px;height:22px}}",
    "</style>",
    "<div class='wrap hidden' data-wrap>",
    "  <button class='bubble' data-bubble aria-label='Ask the helper'><span class='bubble-mark'>" + SPARKLE + "</span><span class='bubble-label'>Ask the helper</span></button>",
    "  <section class='panel hidden' data-panel aria-label='Towards AI helper chat'>",
    "    <header class='head'>",
    "      <div class='brand'><div class='avatar'>" + SPARKLE + "</div><div class='brand-copy'><div class='title'>Towards AI Helper<span class='dot' aria-hidden='true'></span></div><div class='subtitle' data-subtitle></div></div></div>",
    "      <div class='actions'>",
    "        <button class='iconbtn' data-reset type='button' aria-label='Reset conversation' title='Reset conversation'><svg viewBox='0 0 24 24' aria-hidden='true'><path d='M3 3v6h6' fill='none' stroke='currentColor' stroke-width='2.3' stroke-linecap='round' stroke-linejoin='round'/><path d='M3.8 13.1a8 8 0 1 0 2.3-7.2L3 9' fill='none' stroke='currentColor' stroke-width='2.3' stroke-linecap='round' stroke-linejoin='round'/></svg></button>",
    "        <button class='iconbtn' data-close aria-label='Minimize helper' title='Minimize'><svg viewBox='0 0 24 24' aria-hidden='true'><path d='M6 12h12' fill='none' stroke='currentColor' stroke-width='2.4' stroke-linecap='round'/></svg></button>",
    "      </div>",
    "    </header>",
    "    <div class='msgs' data-msgs aria-live='polite'>",
    "      <div class='hello' data-hello><div class='hello-mark'>" + SPARKLE + "</div>",
    "        <div class='hello-title'>Hi! Let's find the right path for you.</div>",
    "        <div class='hello-sub'>Pick what you need. I answer from the current Towards AI pages.</div>",
    "        <div class='prompts' data-prompts></div>",
    "      </div>",
    "    </div>",
    "    <form class='form hidden' data-form>",
    "      <textarea class='input' data-input rows='1' placeholder='Ask a follow-up' data-gramm='false' data-gramm_editor='false' data-enable-grammarly='false'></textarea>",
    "      <button class='send' data-send type='submit' aria-label='Send message'><svg viewBox='0 0 24 24' aria-hidden='true'><path d='M4 12h14M13 6l6 6-6 6' fill='none' stroke='currentColor' stroke-width='2.4' stroke-linecap='round' stroke-linejoin='round'/></svg></button>",
    "    </form>",
    "    <div class='foot'>Guidance from current Towards AI pages.</div>",
    "  </section>",
    "</div>",
  ].join("");

  var wrap = shadow.querySelector("[data-wrap]");
  var bubble = shadow.querySelector("[data-bubble]");
  var panel = shadow.querySelector("[data-panel]");
  // Count distinct browsers in the Toronto reporting day. The collector receives
  // only a rotating random ID, surface, day and highest engagement stage.
  function engagementTracker(surfaceForPage, needsBlogConsent) {
    var noop = function () {};
    if (!window.IntersectionObserver || !window.crypto || !window.crypto.randomUUID) return noop;
    var endpoint = "https://tutor-engagement.bouchard-lf.workers.dev/event";
    var clock = new Intl.DateTimeFormat("en-CA", {timeZone:"America/Toronto",
      year:"numeric", month:"2-digit", day:"2-digit", hour:"2-digit", hourCycle:"h23"});
    var inFlight = new Set();
    var highest = 0;
    var previousKey = "";
    function allowed() {
      return !navigator.webdriver && !navigator.globalPrivacyControl && navigator.doNotTrack !== "1"
        && (!needsBlogConsent || localStorage.getItem("lba-analytics-consent") === "granted")
        && (!window.Cookiebot || Boolean(window.Cookiebot.consent && window.Cookiebot.consent.statistics));
    }
    function record(stage) {
      try {
        if (document.visibilityState !== "visible" || !allowed()) return;
        var surface = surfaceForPage();
        var parts = Object.fromEntries(clock.formatToParts(new Date()).map(function(p) { return [p.type,p.value]; }));
        var day = new Date(Date.UTC(+parts.year,+parts.month-1,+parts.day+(+parts.hour>=4?1:0))).toISOString().slice(0,10);
        var key = "tutor-engagement-v1:" + surface;
        var token = localStorage.getItem(key);
        if (!token || token.slice(0,10) !== day) {
          token = day + ":" + window.crypto.randomUUID();
          localStorage.setItem(key, token);
        }
        if (previousKey !== surface + token) { highest = 0; previousKey = surface + token; }
        highest = Math.max(highest,stage);
        var ackKey = key + ":ack";
        var marker = token + ":" + highest;
        var ack = localStorage.getItem(ackKey) || "";
        var event = {surface:surface, visitor:token.slice(11),day:day,stage:highest};
        if ((ack.slice(0,-2) === token && +ack.slice(-1) >= highest) || inFlight.has(marker)) return event;
        inFlight.add(marker);
        fetch(endpoint, {method:"POST", credentials:"omit", referrerPolicy:"no-referrer", keepalive:true,
          headers:{"Content-Type":"text/plain"}, body:JSON.stringify(event)})
          .then(function(response) {
            if (!response.ok || localStorage.getItem(key) !== token) return;
            var latest = localStorage.getItem(ackKey) || "";
            if (latest.slice(0,-2) !== token || +latest.slice(-1) < +marker.slice(-1)) localStorage.setItem(ackKey,marker);
          }).catch(noop).finally(function(){inFlight.delete(marker);});
        return event;
      } catch (_) { /* Storage and analytics failures must never interrupt chat. */ }
    }
    function visibleStage() {
      if (document.visibilityState !== "visible") return 0;
      var node = panel.getBoundingClientRect().width ? panel : bubble;
      var r = node.getBoundingClientRect();
      if (!r.width || !r.height || getComputedStyle(node).visibility !== "visible") return 0;
      var w = Math.max(0,Math.min(innerWidth,r.right)-Math.max(0,r.left));
      var h = Math.max(0,Math.min(innerHeight,r.bottom)-Math.max(0,r.top));
      if (w*h < r.width*r.height*0.5) return 0;
      var top = document.elementFromPoint(Math.max(0,r.left)+w/2,Math.max(0,r.top)+h/2);
      return top === node.getRootNode().host ? (node === panel ? 2 : 1) : 0;
    }
    function check() { var stage = visibleStage(); if (stage) record(stage); }
    var observer = new IntersectionObserver(check,{threshold:[0,0.5,1]});
    observer.observe(bubble); observer.observe(panel);
    document.addEventListener("visibilitychange",check);
    window.addEventListener("lba:analytics-consent",function(){setTimeout(check,0);});
    // Covers viewport occlusion changes, retry after network loss, and overnight tabs.
    window.setInterval(check,15000);
    record.action = function (event, kind) {
      if (!event) return noop;
      var action = window.crypto.randomUUID();
      function post(result, retry) {
        try {
          if (!allowed()) return;
          fetch(endpoint, {
            method: "POST", credentials: "omit", referrerPolicy: "no-referrer", keepalive: true,
            headers: {"Content-Type": "text/plain"},
            body: JSON.stringify(Object.assign({}, event, {action: action, kind: result})),
          }).then(function (response) {
            if (!response.ok && response.status >= 500) throw new Error("Collector unavailable");
          }).catch(function () {
            if (!retry) setTimeout(function () { post(result, true); }, 1500);
          });
        } catch (_) { /* Analytics must not interrupt the conversation. */ }
      }
      post(kind, false);
      return function (result) { post(result, false); };
    };
    return record;
  }

  var recordEngagement = engagementTracker(function () {
    var academyHost = ["academy.towardsai.com", "academy.towardsai.net"].includes(location.hostname);
    return academyHost || /^\/academy(?:\/|$)/i.test(location.pathname) ? "sales" : "main";
  }, false);
  function trackAction(kind, event) {
    if (!recordEngagement.action) return function () {};
    return recordEngagement.action(event || recordEngagement(3), kind);
  }

  var closeBtn = shadow.querySelector("[data-close]");
  var resetBtn = shadow.querySelector("[data-reset]");
  var form = shadow.querySelector("[data-form]");
  var input = shadow.querySelector("[data-input]");
  var sendBtn = shadow.querySelector("[data-send]");
  var msgs = shadow.querySelector("[data-msgs]");
  var prompts = shadow.querySelector("[data-prompts]");
  var hello = shadow.querySelector("[data-hello]");
  var subtitle = shadow.querySelector("[data-subtitle]");

  function safeString(value) {
    if (value === null || value === undefined) return "";
    return String(value);
  }

  function escapeHtml(value) {
    return safeString(value)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function safeHref(value) {
    try {
      var candidate = safeString(value).trim();
      if (/^www\./i.test(candidate)) candidate = "https://" + candidate;
      var url = new URL(candidate, window.location.href);
      if (url.protocol === "http:" || url.protocol === "https:") return url.href;
    } catch (_error) {}
    return "";
  }

  function displayUrl(value) {
    return safeString(value).replace(/^https?:\/\//i, "").replace(/\/$/, "");
  }

  function splitTrailingUrlPunctuation(value) {
    var url = safeString(value);
    var suffix = "";
    while (/[.,;:!?]$/.test(url)) {
      suffix = url.slice(-1) + suffix;
      url = url.slice(0, -1);
    }
    while (
      url.slice(-1) === ")" &&
      (url.match(/\)/g) || []).length > (url.match(/\(/g) || []).length
    ) {
      suffix = ")" + suffix;
      url = url.slice(0, -1);
    }
    return { url: url, suffix: suffix };
  }

  function renderBasicMarkdown(text) {
    return escapeHtml(text)
      .replace(/`([^`]+)`/g, "<code>$1</code>")
      .replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>");
  }

  function renderInlineMarkdown(text) {
    var output = "";
    var lastIndex = 0;
    var linkPattern =
      /\[([^\]]{1,180})\]\(((?:https?:\/\/|www\.)[^)\s]+)\)|\[((?:https?:\/\/|www\.)[^\]\s]+)\]|((?:https?:\/\/|www\.)[^\s<]+)/g;
    var match;
    while ((match = linkPattern.exec(text)) !== null) {
      output += renderBasicMarkdown(text.slice(lastIndex, match.index));
      var rawUrl = match[2] || match[3] || match[4] || "";
      var suffix = "";
      if (!match[2]) {
        var splitUrl = splitTrailingUrlPunctuation(rawUrl);
        rawUrl = splitUrl.url;
        suffix = splitUrl.suffix;
      }
      var href = safeHref(rawUrl);
      if (href) {
        output +=
          "<a href='" +
          escapeHtml(href) +
          "' target='_blank' rel='noopener noreferrer'>" +
          (match[1] ? renderBasicMarkdown(match[1]) : escapeHtml(displayUrl(rawUrl))) +
          "</a>";
        if (suffix) output += renderBasicMarkdown(suffix);
      } else {
        output += renderBasicMarkdown(match[0]);
      }
      lastIndex = match.index + match[0].length;
    }
    output += renderBasicMarkdown(text.slice(lastIndex));
    return output;
  }

  function isListLine(line) {
    return /^\s*(?:[-*]\s+|\d+\.\s+)/.test(line);
  }

  function renderMarkdown(markdown) {
    var lines = safeString(markdown).replace(/\r\n/g, "\n").split("\n");
    var html = [];
    var index = 0;
    while (index < lines.length) {
      var line = lines[index];
      var trimmed = line.trim();
      if (!trimmed) {
        index += 1;
        continue;
      }
      if (isListLine(line)) {
        var ordered = /^\s*\d+\.\s+/.test(line);
        var tag = ordered ? "ol" : "ul";
        var items = [];
        while (index < lines.length && isListLine(lines[index])) {
          items.push(
            "<li>" +
              renderInlineMarkdown(lines[index].replace(/^\s*(?:[-*]\s+|\d+\.\s+)/, "")) +
              "</li>",
          );
          index += 1;
        }
        html.push("<" + tag + ">" + items.join("") + "</" + tag + ">");
        continue;
      }
      var paragraph = [trimmed];
      index += 1;
      while (index < lines.length && lines[index].trim() && !isListLine(lines[index])) {
        paragraph.push(lines[index].trim());
        index += 1;
      }
      html.push("<p>" + renderInlineMarkdown(paragraph.join(" ")) + "</p>");
    }
    return "<div class='md'>" + html.join("") + "</div>";
  }

  function visitorId() {
    try {
      var key = "towards_ai_helper_visitor";
      var existing = window.localStorage.getItem(key);
      if (existing) return existing;
      var id =
        Date.now().toString(36) + "-" + Math.random().toString(36).slice(2, 12);
      window.localStorage.setItem(key, id);
      return id;
    } catch (_error) {
      return "";
    }
  }

  function normalizePath(pathname) {
    var path = pathname || "/";
    path = path.replace(/\/+$/, "");
    return path || "/";
  }

  function isSignedIn() {
    try {
      if (window.Thinkific && window.Thinkific.current_user) return true;
      if (document.body && document.body.classList.contains("logged-in")) return true;
      if (document.getElementById("wpadminbar")) return true;
      if (/wordpress_logged_in|thinkific_user|signed_in/i.test(document.cookie || "")) {
        return true;
      }
      var signOutLink = document.querySelector(
        "a[href*='sign_out'],a[href*='logout'],a[href*='/account']",
      );
      return Boolean(signOutLink && /sign out|logout|account/i.test(signOutLink.textContent || ""));
    } catch (_error) {
      return false;
    }
  }

  function isBlockedPath() {
    var path = normalizePath(window.location.pathname);
    var privatePath = [
      "courses/take", "enroll", "order", "checkout", "cart", "users", "account",
      "admin", "wp-admin", "wp-login", "wp-json", "wp-content", "wp-includes",
      "xmlrpc.php",
    ].some(function (prefix) {
      return path.replace(/^\//, "").indexOf(prefix) === 0;
    });
    return privatePath || new URLSearchParams(window.location.search).has("preview");
  }

  function pageAllowed(config) {
    if (!config || isSignedIn() || isBlockedPath()) return false;
    var host = window.location.hostname.toLowerCase();
    var path = normalizePath(window.location.pathname);
    if (!Array.isArray(config.allowedHosts) || !config.allowedHosts.some(function (item) {
      return item.toLowerCase() === host;
    })) return false;
    if (
      Array.isArray(config.siteWideHosts) &&
      config.siteWideHosts
        .map(function (item) { return item.toLowerCase(); })
        .indexOf(host) !== -1
    ) {
      return true;
    }
    var paths = config.allowedPathsByHost && config.allowedPathsByHost[host];
    if (!paths && host.indexOf("www.") === 0) {
      paths = config.allowedPathsByHost && config.allowedPathsByHost[host.slice(4)];
    }
    return Array.isArray(paths) && paths.indexOf(path) !== -1;
  }

  function setVisible(visible) {
    state.visible = visible;
    wrap.classList.toggle("hidden", !visible);
    if (!visible) {
      state.open = false;
      panel.classList.add("hidden");
      bubble.classList.remove("hidden");
    }
  }

  function setOpen(open) {
    if (open) recordEngagement(2);
    state.open = open;
    panel.classList.toggle("hidden", !open);
    bubble.classList.toggle("hidden", open);
    if (open) setTimeout(function () { input.focus(); }, 50);
  }

  function contextPayload() {
    return {
      url: window.location.href.split("#", 1)[0],
      pageTitle: document.title || "",
      referrer: document.referrer || "",
      signedIn: isSignedIn(),
    };
  }

  function appendMessage(role, text, sources) {
    var node = document.createElement("div");
    node.className = "msg " + (role === "user" ? "user" : "assistant");
    node.innerHTML = role === "assistant" ? renderMarkdown(text) : escapeHtml(text);
    if (role === "assistant" && sources && sources.length) {
      var sourceWrap = document.createElement("div");
      sourceWrap.className = "sources";
      sources.slice(0, 3).forEach(function (source) {
        var a = document.createElement("a");
        a.className = "source";
        a.href = source.url;
        a.target = "_blank";
        a.rel = "noopener noreferrer";
        a.textContent = source.title || source.kind || "Source";
        sourceWrap.appendChild(a);
      });
      node.appendChild(sourceWrap);
    }
    msgs.appendChild(node);
    msgs.scrollTop = msgs.scrollHeight;
    return node;
  }

  function setBusy(busy) {
    state.streaming = busy;
    var coolingDown = Date.now() < state.retryUntil;
    sendBtn.disabled = busy || coolingDown;
    input.disabled = busy;
    Array.prototype.forEach.call(prompts.querySelectorAll("button"), function (button) {
      button.disabled = busy || coolingDown || state.firstMessageSent;
    });
  }

  // Honor the server's Retry-After without silently re-sending anything.
  // Clamp to a day, the longest server window, and keep local reset from
  // bypassing the same visitor's cooldown.
  function rateLimitWait(value) {
    var seconds = /^[0-9]+$/.test(String(value || "")) ? Number(value) : 60;
    return Math.max(1, Math.min(seconds, 86400));
  }

  function startCooldown(seconds) {
    state.retryUntil = Math.max(state.retryUntil, Date.now() + seconds * 1000);
    if (state.retryTimer) clearTimeout(state.retryTimer);
    state.retryTimer = setTimeout(function () {
      state.retryTimer = null;
      if (!state.streaming) setBusy(false);
    }, state.retryUntil - Date.now() + 50);
  }

  function waitLabel(seconds) {
    if (seconds < 60) return seconds + " seconds";
    if (seconds < 3600) return "about " + Math.ceil(seconds / 60) + " minutes";
    return "about " + Math.ceil(seconds / 3600) + " hours";
  }

  function showInput() {
    var awaitingOther = Boolean(state.flow && state.flow.awaitingOther);
    // During the course finder the box stays open: typing anything switches to
    // a typed conversation with the model (see converseFromFlow).
    form.classList.toggle("hidden", !state.firstMessageSent && !state.flow);
    if (!awaitingOther) input.placeholder = state.flow ? DECIDE_FLOW.askPlaceholder : "Ask a follow-up";
  }

  function showTyping() {
    var node = appendMessage("assistant", "");
    node.classList.add("empty");
    node.setAttribute("aria-label", "Thinking");
    node.innerHTML = "<i></i><i></i><i></i>";
    return node;
  }

  // Course-finder turns first, then the most recent turns, within the 8-turn
  // window the API keeps (HELPER_MAX_HISTORY_TURNS).
  function historyForRequest() {
    var prior = state.messages.slice(0, -1);
    var room = Math.max(0, 8 - state.pinned.length);
    return state.pinned.concat(room ? prior.slice(-room) : []);
  }

  // onUnanswered (optional): called instead of showing "I couldn't verify…"
  // when the server has no supported answer.
  function send(text, selectedPrompt, after, onUnanswered) {
    text = safeString(text).trim();
    if (!text || state.streaming || Date.now() < state.retryUntil) return;
    var result = null;
    var outcome = trackAction("request");
    var failure = "failed";
    hello.classList.add("hidden");
    var userNode = appendMessage("user", text);
    state.messages.push({ role: "user", content: text });
    setBusy(true);
    var loading = showTyping();
    var generation = state.generation;

    fetch(apiBase + "/api/helper/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        query: text,
        selectedPrompt: selectedPrompt || "",
        visitorId: state.visitorId,
        threadId: state.threadId,
        // Typed course-choice talk gets a reply in the model's own words; a
        // direct question ("…?") keeps the strict, question-checked path.
        advisor: Boolean(state.advisor && !/\?\s*$/.test(text)),
        history: historyForRequest(),
        context: contextPayload(),
      }),
    })
      .then(function (response) {
        if (!response.ok) {
          if (response.status === 429) {
            failure = "limited";
            var seconds = rateLimitWait(response.headers.get("Retry-After"));
            if (generation === state.generation) startCooldown(seconds);
            throw new Error(
              "You've reached the chat limit. Try again in " + waitLabel(seconds) +
                ". Your conversation is still here. You can also " + contactLinkMarkdown + "."
            );
          }
          throw new Error(
            "The helper is unavailable on this page. Please " +
              contactLinkMarkdown +
              "."
          );
        }
        return response.json();
      })
      .then(function (payload) {
        outcome(payload && payload.answer ? "reply" : "failed");
        if (generation !== state.generation) return;
        result = payload;
        state.threadId = payload.threadId || state.threadId;
        if (onUnanswered && payload.status === "insufficient_evidence") {
          loading.parentNode.removeChild(loading);
          state.firstMessageSent = true;
          onUnanswered();
          return;
        }
        loading.classList.remove("empty");
        loading.removeAttribute("aria-label");
        loading.innerHTML = renderMarkdown(payload.answer || "I could not answer that.");
        if (payload.sources && payload.sources.length) {
          var sourceWrap = document.createElement("div");
          sourceWrap.className = "sources";
          payload.sources.slice(0, 3).forEach(function (source) {
            var a = document.createElement("a");
            a.className = "source";
            a.href = source.url;
            a.target = "_blank";
            a.rel = "noopener noreferrer";
            a.textContent = source.title || source.kind || "Source";
            sourceWrap.appendChild(a);
          });
          loading.appendChild(sourceWrap);
        }
        state.messages.push({ role: "assistant", content: payload.answer || "" });
        state.firstMessageSent = true;
        prompts.classList.add("hidden");
        showInput();
      })
      .catch(function (error) {
        outcome(failure);
        if (generation !== state.generation) return;
        loading.classList.remove("empty");
        loading.removeAttribute("aria-label");
        loading.innerHTML = renderMarkdown(
          error.message ||
            "Something went wrong. Please " + contactLinkMarkdown + "."
        );
        // A rate-limited request never became a server turn. Restore the
        // user's draft and avoid adding the rejected message to future history.
        if (failure === "limited") {
          state.messages.pop();
          if (userNode.parentNode) userNode.parentNode.removeChild(userNode);
          if (state.firstMessageSent) input.value = text;
        }
        // Before any answer, keep the starters reachable so the visitor can retry.
        if (!state.firstMessageSent) hello.classList.remove("hidden");
      })
      .finally(function () {
        if (generation !== state.generation) return;
        setBusy(false);
        if (failure !== "limited") input.value = "";
        input.style.height = "auto";
        if (after) after(result);
        msgs.scrollTop = msgs.scrollHeight;
      });
  }

  // ---- "Help me decide" course finder (data: DECIDE_FLOW at the top) --------

  function courseLink(key, bold) {
    var course = DECIDE_FLOW.courses[key];
    if (!course) return "";
    return "[" + (bold ? "**" + course.name + "**" : course.name) + "](" + course.url + ")";
  }

  function fillCourseLinks(text) {
    return safeString(text).replace(/\{\{([A-Z]+)\}\}/g, function (_match, key) {
      return courseLink(key, false);
    });
  }

  function questionSkipped(question, answers) {
    return Boolean(question.skipWhenGoal && question.skipWhenGoal.indexOf(answers.goal) !== -1);
  }

  // Returns {text, considering}: the pre-written draft and the course names it
  // recommends (so a short follow-up like "how long is it?" has a referent).
  function buildDecideDraft(answers) {
    var rec = null;
    // A typed goal has no mapping. A typed background still works for goals
    // whose advice does not depend on it ("*:" entries such as work, company).
    if (answers.goal !== "other") {
      rec =
        (answers.background !== "other" &&
          DECIDE_FLOW.recommendations[answers.background + ":" + answers.goal]) ||
        DECIDE_FLOW.recommendations["*:" + answers.goal] ||
        null;
    }
    if (!rec) {
      return {
        text: fillCourseLinks(DECIDE_FLOW.fallback) + "\n\n" + DECIDE_FLOW.fallbackClosing,
        considering: [],
      };
    }
    var parts = [];
    if (rec.picks.length === 1 && !rec.heading) {
      parts.push(DECIDE_FLOW.singleHeading + " " + courseLink(rec.picks[0].course, true) + "\n\n" + rec.picks[0].why);
    } else {
      parts.push(
        (rec.heading || DECIDE_FLOW.routeHeading) + "\n" +
          rec.picks.map(function (pick, index) {
            return (index + 1) + ". " + courseLink(pick.course, true) + ": " + pick.why;
          }).join("\n")
      );
    }
    if (rec.extra) parts.push(fillCourseLinks(rec.extra));
    if (answers.learning === "mentor") parts.push(fillCourseLinks(DECIDE_FLOW.mentorNote));
    parts.push(rec.closing || DECIDE_FLOW.closing);
    return {
      text: parts.join("\n\n"),
      considering: rec.picks.map(function (pick) { return DECIDE_FLOW.courses[pick.course].name; }),
    };
  }

  function startDecideFlow() {
    trackAction("finder_start");
    hello.classList.add("hidden");
    appendMessage("user", DECIDE_FLOW.starter);
    state.flow = { step: -1, answers: {}, labels: {}, awaitingOther: "" };
    appendMessage("assistant", DECIDE_FLOW.intro);
    askNextQuestion();
    // The text box is open for the whole finder: typed questions get answered.
    showInput();
  }

  function askNextQuestion() {
    var flow = state.flow;
    var questions = DECIDE_FLOW.questions;
    // Scan from the start: typed text may answer a later question while the
    // current one is still open, and that one must be asked again, not skipped.
    for (var index = 0; index < questions.length; index += 1) {
      if (!questionSkipped(questions[index], flow.answers) && !flow.answers[questions[index].id]) {
        flow.step = index;
        renderQuestion(questions[index]);
        return;
      }
    }
    finishDecideFlow();
  }

  function renderQuestion(question) {
    appendMessage("assistant", question.ask);
    var group = document.createElement("div");
    group.className = "choices";
    group.setAttribute("role", "group");
    group.setAttribute("aria-label", question.summary);
    question.options.forEach(function (option) {
      var button = document.createElement("button");
      button.type = "button";
      button.className = "chip";
      button.textContent = option.label;
      button.addEventListener("click", function () {
        answerQuestion(question, option.id, option.label);
      });
      group.appendChild(button);
    });
    var other = document.createElement("button");
    other.type = "button";
    other.className = "chip other";
    other.textContent = DECIDE_FLOW.otherLabel;
    other.addEventListener("click", function () {
      if (!state.flow) return;
      other.classList.add("on");
      state.flow.awaitingOther = question.id;
      showInput();
      input.placeholder = question.otherPlaceholder;
      input.focus();
      msgs.scrollTop = msgs.scrollHeight;
    });
    group.appendChild(other);
    msgs.appendChild(group);
    msgs.scrollTop = msgs.scrollHeight;
  }

  function answerQuestion(question, value, label) {
    var flow = state.flow;
    if (!flow || DECIDE_FLOW.questions[flow.step] !== question) return;
    Array.prototype.forEach.call(msgs.querySelectorAll(".choices"), function (node) {
      node.parentNode.removeChild(node);
    });
    trackAction("finder_answer");
    flow.answers[question.id] = value;
    flow.labels[question.id] = label;
    flow.awaitingOther = "";
    input.value = "";
    input.style.height = "auto";
    showInput();
    appendMessage("user", label);
    askNextQuestion();
  }

  function finishDecideFlow() {
    var flow = state.flow;
    var draft = buildDecideDraft(flow.answers);
    appendMessage("assistant", draft.text);
    trackAction("recommendation");
    var profile = DECIDE_FLOW.questions
      .filter(function (q) { return flow.labels[q.id]; })
      .map(function (q) { return q.summary + ": " + flow.labels[q.id]; })
      .join("; ");
    var visitorTurn = "About me: " + profile + ".";
    if (draft.considering.length) {
      visitorTurn += " I'm considering " + draft.considering.join(" and ") + ".";
    }
    // These turns ride along with every follow-up so the model knows who it is
    // talking to and what was already recommended. ChatTurn caps content at 2000.
    state.pinned = [
      { role: "user", content: DECIDE_FLOW.starter },
      { role: "assistant", content: "To recommend a course, I asked about your coding background, your main goal and how you like to learn." },
      { role: "user", content: visitorTurn.slice(0, 1900) },
      { role: "assistant", content: draft.text.slice(0, 1900) },
    ];
    state.flow = null;
    state.firstMessageSent = true;
    prompts.classList.add("hidden");
    setBusy(false);
    showInput();
    input.focus();
  }

  // Read free text like "im an ai engineer, i want a course around agents":
  // every unanswered finder question whose option "match" fits gets answered.
  // A visitor who says they want to *become* an engineer is not one yet.
  function interpretTyped(text) {
    var found = {};
    var lowered = text.toLowerCase();
    DECIDE_FLOW.questions.forEach(function (question) {
      for (var i = 0; i < question.options.length; i += 1) {
        var option = question.options[i];
        if (!option.match) continue;
        if (option.id === "dev" && /becom(e|ing) an? |switch(ing)? (career|to|into)|transition(ing)? (to|into)|move into|not (an? )?(expert|experienced|senior|professional)|no experience/.test(lowered)) continue;
        if (new RegExp(option.match, "i").test(lowered)) {
          found[question.id] = option;
          return;
        }
      }
    });
    return found;
  }

  function flowProfile(flow) {
    return DECIDE_FLOW.questions
      .filter(function (q) { return flow.labels[q.id]; })
      .map(function (q) { return q.summary + ": " + flow.labels[q.id]; })
      .join("; ");
  }

  // Once the visitor types anything, the finder stops offering buttons and the
  // model replies in its own words (Louis, 2026-12-03: "from the point where
  // people type, I want you to type back and customize the answers"). What the
  // text already tells us is kept, so the model never asks it again.
  function converseFromFlow(typed) {
    var flow = state.flow;
    var found = interpretTyped(typed);
    DECIDE_FLOW.questions.forEach(function (question) {
      var option = found[question.id];
      if (!option || flow.answers[question.id]) return;
      flow.answers[question.id] = option.id;
      flow.labels[question.id] = option.label;
    });
    Array.prototype.forEach.call(msgs.querySelectorAll(".choices"), function (node) {
      node.parentNode.removeChild(node);
    });
    var profile = flowProfile(flow);
    var missing = DECIDE_FLOW.questions.filter(function (q) {
      return !flow.answers[q.id] && !questionSkipped(q, flow.answers);
    });
    state.pinned = [
      { role: "user", content: DECIDE_FLOW.starter },
      { role: "assistant", content: DECIDE_FLOW.intro },
    ];
    if (profile) {
      state.pinned.push({ role: "user", content: ("About me so far: " + profile + ".").slice(0, 1900) });
    }
    state.pinned.push({
      role: "assistant",
      content: missing.length
        ? "To recommend a course I still need to know: " +
          missing.map(function (q) { return q.summary; }).join(", ") +
          ". I'll answer what you say and ask about those in my own words."
        : "I know enough to recommend a course; I'll answer what you say directly.",
    });
    state.flow = null;
    state.advisor = true;
    state.firstMessageSent = true;
    prompts.classList.add("hidden");
    send(typed, DECIDE_FLOW.starter, showInput, function () {
      // The model had nothing it could support: never "I couldn't verify",
      // move on in words with what the visitor already told us.
      if (flow.answers.goal) {
        var draft = buildDecideDraft(flow.answers);
        appendMessage("assistant", DECIDE_FLOW.typedFallback + " " + draft.text);
        trackAction("recommendation");
        state.messages.push({ role: "assistant", content: draft.text });
      } else if (missing.length) {
        appendMessage("assistant", DECIDE_FLOW.typedFallback + " " + missing[0].ask);
        state.messages.push({ role: "assistant", content: missing[0].ask });
      }
    });
  }

  function startStarter(text) {
    if (state.streaming || state.flow || state.firstMessageSent || Date.now() < state.retryUntil) return;
    state.selectedPrompt = text;
    if (text === DECIDE_FLOW.starter) {
      startDecideFlow();
      return;
    }
    send(text, text);
  }

  function renderPrompts() {
    prompts.innerHTML = "";
    (state.config.forcedPrompts || []).forEach(function (text) {
      var button = document.createElement("button");
      button.type = "button";
      button.className = "prompt";
      button.innerHTML = "<span>" + escapeHtml(text) + "</span>" + ARROW;
      button.addEventListener("click", function () {
        startStarter(text);
      });
      prompts.appendChild(button);
    });
  }

  function resetConversation() {
    if (!state.config) return;
    // Any reply still in flight belongs to the previous conversation.
    state.generation += 1;
    state.threadId = "";
    state.messages = [];
    state.firstMessageSent = false;
    state.selectedPrompt = "";
    state.flow = null;
    state.advisor = false;
    state.pinned = [];
    Array.prototype.forEach.call(msgs.querySelectorAll(".msg, .choices"), function (node) {
      node.parentNode.removeChild(node);
    });
    hello.classList.remove("hidden");
    prompts.classList.remove("hidden");
    renderPrompts();
    setBusy(false);
    input.value = "";
    input.style.height = "auto";
    showInput();
    msgs.scrollTop = 0;
  }

  bubble.addEventListener("click", function () {
    setOpen(true);
  });
  closeBtn.addEventListener("click", function () {
    setOpen(false);
  });
  resetBtn.addEventListener("click", resetConversation);
  form.addEventListener("submit", function (event) {
    event.preventDefault();
    if (Date.now() < state.retryUntil) return;
    if (state.flow) {
      var typed = safeString(input.value).trim();
      if (!typed || state.streaming) return;
      converseFromFlow(typed);
      return;
    }
    send(input.value, state.selectedPrompt);
  });
  input.addEventListener("keydown", function (event) {
    if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
      event.preventDefault();
      if (typeof form.requestSubmit === "function") form.requestSubmit();
      else form.dispatchEvent(new Event("submit", { cancelable: true }));
    }
  });
  input.addEventListener("input", function () {
    input.style.height = "auto";
    input.style.height = Math.min(input.scrollHeight, 116) + "px";
  });

  function refreshVisibility() {
    if (!state.config) return;
    setVisible(pageAllowed(state.config));
  }

  function init() {
    fetch(apiBase + "/api/helper/config")
      .then(function (response) { return response.json(); })
      .then(function (config) {
        state.config = config;
        subtitle.textContent = document.title || "Course and training guidance";
        renderPrompts();
        showInput();
        refreshVisibility();
      })
      .catch(function () {
        setVisible(false);
      });
  }

  window.addEventListener("thnc.current_user-initialized", refreshVisibility);
  setTimeout(refreshVisibility, 1000);
  init();
})();
