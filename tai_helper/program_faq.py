"""Program answers from official Towards AI descriptions; mentorship checked 2026-12-25."""
import re
from html import escape
from urllib.parse import urlsplit

from .catalog import offer_ids_for_query

MENTOR = "https://towardsai.com/academy/mentorship/"
AGENTS = "https://towardsai.com/academy/agent-engineering/"
FAQ_URL = "https://towardsai-tutors-tai-helper.hf.space/program-faq"
# Keep the public FAQ and the words returned by the helper on the same source.
TOPICS = {
    "overview": ("Does Towards AI offer mentorship?",
                 "Yes. Towards AI offers mentorship for engineers working on real AI projects. Bring design decisions, code or career questions to group Q&A, and follow up with mentors by text."),
    "time": ("How long does Agent Engineering take?",
             "Allow roughly 40–70 hours for Agent Engineering, including the projects and capstone. The scope and ambition of your own project affect the time."),
    "career": ("How can I prepare for an AI engineering role?",
               "Bring a project in progress, specific questions and, if you have one, a target job description. Mentors can review your résumé, suggest additions, identify skills or materials to focus on, and help with interview preparation in group Q&A and asynchronously in chat. A dedicated multi-hour private interview-prep session is outside the offer."),
    "calls": ("What are the live sessions like?",
              "The individual mentorship includes two live group Q&A sessions each week at rotating times. Bring a project, architecture decision, bug or career question. Ask or listen. The members’ channel provides written answers between calls. For the current schedule, check the mentorship page and member calendar."),
    "projects": ("Can I bring personal projects or private questions?",
                 "Yes. Personal projects, course projects, deployed systems and real engineering decisions are welcome in mentorship. Live group Q&A, written answers and project reviews are included. For confidential company details, ask the team what can be discussed privately before sharing them."),
    "resources": ("What practical resources do mentees get?",
                  "A new production blueprint arrives each month; the mentorship also includes the 10-hour AI Engineering Fundamentals video course while the membership is active. For ordinary coursework questions, use the course tutor, forums or Discord."),
    "plans": ("Are expert workshops, internships or partner perks included?",
              "Expert workshops are listed as scheduled. Internship and publishing opportunities can be earned by standout members, but are never guaranteed. Ask the team about any specific workshop, credit or partner perk before relying on it."),
}
PATTERNS = {
    "time": r"\b(hours?|duration|workload|how long|time commitment)\b",
    "career": r"\b(interviews?|r[ée]sum[ée]s?|cv|career|job description|transition|switch roles)\b",
    "calls": r"\b(calls?|sessions?|weekly|pacific|schedule|time zone|live q&a|one.on.one|1.on.1|group|office hours)\b",
    "projects": r"\b(personal|small projects?|private|async\w*|direct message|dm|real projects?|own projects?|project feedback)\b",
    "resources": r"\b(blueprints?|monthly resources?|practical resources?)\b",
    "plans": r"\b(workshops?|internships?|partnerships?|perks?|credits?|placements?)\b",
}


def program_answer(query, user_history, url):
    q = query.casefold()
    # The sales catalog owns current commercial terms and entitlement questions.
    if re.search(r"\b(free preview|certificate|price|cost|refund|cancel\w*|discount|tuition|lifetime|billing|subscription|which courses|course access)\b", q):
        return None
    path = urlsplit(url).path.rstrip("/")
    history = " ".join(user_history[-2:]).casefold()
    mentor = bool(re.search(r"\bmentor(?:s|ship|ing)?\b", q))
    agent = bool(re.search(r"\bagent(?:ic ai)? engineering\b", q))
    full_stack = bool(re.search(r"\bfull[ -]stack\b", q))
    if not (mentor or agent or full_stack) and not offer_ids_for_query(query):
        mentor = "mentor" in history or path == "/academy/mentorship"
        agent = "agent engineering" in history or path == "/academy/agent-engineering"
    topics = [k for k, pattern in PATTERNS.items() if re.search(pattern, q)
              and ((agent and k == "time") or (mentor and k != "time"))]
    if not topics and mentor and not agent and not full_stack and re.search(r"(do you (?:have|offer) (?:a |any )?mentor|is there (?:a |any )?mentor|find mentors|what is (?:the |your )?mentorship)", q):
        topics = ["overview"]
    if not topics:
        return None
    return "\n\n".join(TOPICS[k][1] for k in topics), topics[0]


def public_page():
    sections = "".join(f'<section id="{key}"><h2>{escape(question)}</h2><p>{escape(answer)}</p></section>'
                       for key, (question, answer) in TOPICS.items())
    return ('<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width">'
            '<title>Towards AI program FAQ</title><main style="max-width:44rem;margin:2rem auto;font:18px/1.55 system-ui">'
            '<h1>Towards AI program FAQ</h1><p>Program guidance; individual mentorship details checked December 25, 2026.</p>'
            + sections + f'<p><a href="{MENTOR}">Mentorship program</a> · <a href="{AGENTS}">Agent Engineering</a></p></main></html>')
