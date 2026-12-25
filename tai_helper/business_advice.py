"""Bounded founder/team advice, separate from commercial terms and project delivery."""
from __future__ import annotations

import re

from .catalog import pages

_MENTOR = "https://towardsai.com/academy/mentorship/"
_WORK = "https://towardsai.com/academy/ai-for-work/"
_PYTHON = "https://towardsai.com/academy/python-for-ai-engineering/"
_FULL_STACK = "https://towardsai.com/academy/full-stack-ai-engineering/"
_AGENT = "https://towardsai.com/academy/agent-engineering/"
_ENTERPRISE = "https://towardsai.com/enterpriseenablement/"
_HOLIDAY = "https://towardsai.com/academy/holiday/"

_ROLE = re.compile(
    r"\b(?:co[- ]?founder|founder|ceo|business owner|entrepreneur|"
    r"(?:my|our) (?:company|business|staff|employees|engineering team)|"
    r"(?:run|own|lead|manage|running|building) (?:a |an |my |our )?(?:(?:\d+[ -](?:person|employee)|small|mid[- ]size[d]?|medium[- ]sized|growing|large) )?(?:company|business|agency|team|firm)|"
    r"fondateur|fondatrice|dirigeant|dirigeante)\b",
    re.IGNORECASE,
)
_GOAL = re.compile(
    r"\b(?:deploy\w*|implement\w*|production|consult\w*|clients?|"
    r"enterprise|train\w* (?:my|our|the) (?:team|staff|employees|developers)|"
    r"hir\w* (?:forward[- ]deployed |ai |software )?engineers?|"
    r"forward[- ]deployed|FDEs?|déploi\w*|recrut\w*|former (?:mon|notre|mes|nos))\b",
    re.IGNORECASE,
)
_GUIDANCE = re.compile(
    r"\b(?:mentor\w*|learn\w*|course\w*|program\w*|bundles?|"
    r"recommend\w*|start\w*|advice|training|train\w*|"
    r"non[- ]technical|coding|code|deploy\w*|hiring|FDEs?|"
    r"formation|cours|mentorat|recommand\w*)\b",
    re.IGNORECASE,
)
# Specific prices, entitlement, refunds, guarantees and other precise terms
# still use their verified policy/offer evidence, not this advice.
_TERMS = re.compile(
    r"\b(?:price|pricing|cost|how much|payment|refund|cancel\w*|discount|"
    r"coupon|lifetime|subscription|billing|guarantee|certificate|"
    r"prerequisites?|hours?|schedule|duration|how long|"
    r"prix|tarif|combien|rembourse\w*|rabais|annul\w*)\b",
    re.IGNORECASE,
)
_NONCODER = re.compile(
    r"\b(?:non[- ]technical|non[- ]coder|never coded|no (?:coding|programming|python)(?: experience)?|"
    r"(?:do not|don't|dont|cannot|can't|cant|haven't|have not) (?:know how to )?(?:code|coded|program|programmed)|"
    r"new to (?:coding|python|programming)|beginner in (?:coding|python)|"
    r"not (?:an? )?(?:engineer|developer|coder)|"
    r"ne (?:sais|code) pas|sans (?:expérience|connaissance) (?:en |de )?(?:code|python|programmation))\b",
    re.IGNORECASE,
)
_FRENCH = re.compile(r"\b(?:bonjour|je suis|je souhaite|j'aimerais|comment|mon entreprise|notre entreprise|mentorat|déploiement|recruter)\b", re.IGNORECASE)


def business_answer(query: str, user_history: list[str]) -> tuple[str, list[dict[str, str]]] | None:
    """Give a relevant recommendation when both ownership and business goals are explicit.

    Use only visitor turns to identify the goal. Do not hijack unrelated follow-ups,
    price questions, or a pure individual course question. Advice is not a promise
    of placements or private consulting hours; current commercial terms stay on
    official pages.
    """
    question = query.strip()
    if not question or _TERMS.search(question):
        return None
    history = [turn for turn in user_history[-4:] if turn.strip()]
    context = " ".join([*history, question])
    if not (_ROLE.search(context) and _GOAL.search(context)):
        return None
    repair = bool(re.fullmatch(r"(?:\?{1,5}|what\??|why\??|sorry\??|huh\??|quoi\??)", question, re.IGNORECASE))
    if not (repair or _GUIDANCE.search(question) or _GOAL.search(question)):
        return None
    # A named course's specific technical/coverage question is not a founder query.
    if re.search(r"\b(?:cover|include|teach|contains?|syllabus|prerequis\w*)\b", question, re.IGNORECASE) and not _GOAL.search(question):
        return None

    # Keep the same freshness guarantee as ordinary grounded sales replies.
    urls = {page.get("url") for page in pages()}
    if not {_MENTOR, _WORK, _PYTHON, _FULL_STACK, _AGENT, _ENTERPRISE} <= urls:
        return None

    noncoder = bool(_NONCODER.search(context))
    holiday = bool(re.search(r"\b(?:holiday|new year|bundle|forfait)\b", question, re.IGNORECASE))
    fr = bool(_FRENCH.search(question) or (repair and _FRENCH.search(context)))
    if fr:
        lead = "Vous voulez développer une capacité de déploiement IA dans votre entreprise, pas seulement apprendre à coder."
        personal = (
            f"**Pour vous :** commencez par [Master AI for Work]({_WORK}), pensé pour les professionnels et dirigeants sans exigences de code. "
            f"Si vous voulez développer vous-même, ajoutez [Beginner Python]({_PYTHON}) avant les cours techniques."
            if noncoder else
            f"**Pour vous :** [Master AI for Work]({_WORK}) aide les dirigeants à prendre en main les usages de l’IA. Si vous codez et voulez construire, choisissez [Full Stack]({_FULL_STACK}) puis [Agent Engineering]({_AGENT})."
        )
        engineer = "Pour vos développeurs, commencez par Full Stack puis Agent Engineering selon leurs bases en Python."
        mentor = f"**Mentorat :** le [programme individuel]({_MENTOR}) propose deux Q&A live par semaine, des réponses écrites, des revues et un blueprint de production mensuel. Vous pouvez y discuter de vos décisions techniques."
        team = f"**Pour l’équipe :** [l’offre entreprise]({_ENTERPRISE}) propose formation et déploiements adaptés aux besoins. Je testerais les candidats FDE sur un cas concret, de la définition du besoin à un système évalué et intégré. Ce n’est pas un service de placement ni une garantie d’embauche."
        additional = f"Comparez aussi [l’offre de fin d’année]({_HOLIDAY}) et le mentorat individuel sur leurs pages actuelles." if holiday else ""
        close = "Cherchez-vous d’abord à vous former comme dirigeant, à former vos développeurs existants ou à recruter une nouvelle équipe technique ?"
    else:
        lead = "You want to build deployment capability for your business, not just pick a coding course."
        personal = (
            f"**For you:** start with [Master AI for Work]({_WORK}), designed for non-coding professionals and leaders. "
            f"If you want to build systems yourself, take [Beginner Python]({_PYTHON}) before the engineering courses."
            if noncoder else
            f"**For you:** [Master AI for Work]({_WORK}) is the non-coding leadership path. If you already code and want to build systems, choose [Full Stack]({_FULL_STACK}) then [Agent Engineering]({_AGENT})."
        )
        engineer = "For developers on your team, I would recommend Full Stack first and Agent Engineering next, based on their Python skills."
        mentor = f"**Mentorship:** the [individual program]({_MENTOR}) gives you two live group Q&As per week, written answers, reviews and a monthly production blueprint. Bring real architecture and deployment decisions for feedback."
        team = f"**For your team:** [enterprise enablement]({_ENTERPRISE}) offers scoped training and custom AI deployments. I would assess forward-deployed engineer candidates on a client use case: scoping, integration, evaluation and rollout. There is no hiring or placement guarantee."
        additional = f"Compare the [current holiday bundle]({_HOLIDAY}) and the individual mentorship on their official offer pages." if holiday else ""
        close = "Which matters most right now: developing your own technical judgment, upskilling existing developers, or hiring a new engineering team?"
    # Answer the latest focused follow-up rather than repeating the full
    # recommendation. A frustrated short reply gets a useful reorientation.
    past = " ".join(history)
    follow_up = bool(_ROLE.search(past) and _GOAL.search(past))
    if repair:
        acknowledgement = (
            "Désolé, je n’ai pas répondu directement à votre besoin."
            if fr else "Sorry, I wasn't answering your actual goal."
        )
        paragraphs = [acknowledgement, personal, mentor, team, close]
    elif follow_up and re.search(r"\b(?:hir\w*|forward[- ]deployed|FDEs?|recrut\w*|candidats?)\b", question, re.IGNORECASE):
        paragraphs = [team, engineer, close]
    elif follow_up and re.search(r"\b(?:mentor\w*|mentorat)\b", question, re.IGNORECASE):
        paragraphs = [mentor, personal, additional, close]
    elif follow_up and re.search(r"\b(?:python|cod\w*|learn\w*|cours\w*|formation)\b", question, re.IGNORECASE):
        paragraphs = [personal, engineer, additional, close]
    else:
        paragraphs = [lead, personal + " " + engineer, mentor, team, additional, close]
    sources = [
        {"title": "Individual mentorship", "url": _MENTOR, "kind": "program_advice"},
        {"title": "Master AI for Work", "url": _WORK, "kind": "program_advice"},
        {"title": "Enterprise AI Enablement", "url": _ENTERPRISE, "kind": "program_advice"},
    ]
    return "\n\n".join(p for p in paragraphs if p), sources
