#!/usr/bin/env python3
"""
MP Response Drafter
-------------------
Reads constituent correspondence -> analyzes it -> researches the topic on the web
-> drafts a formal reply in a configured MP voice -> saves a DRAFT for human review.

Usage:
    export ANTHROPIC_API_KEY=sk-ant-...
    pip install anthropic
    python mp_response_drafter.py letter.txt
    python mp_response_drafter.py inbox/            # every .txt / .eml / .md in a folder
    python mp_response_drafter.py letter.eml --notes positions.md

Optional env var:
    CLAUDE_MODEL   (default: claude-sonnet-5-5)

IMPORTANT: Output is a DRAFT for office staff / the MP to review. The tool never sends
anything. Voting records, quotes, and bill details must be verified before sending.
"""

import argparse
import datetime
import json
import os
import re
import sys
from email import policy
from email.parser import BytesParser
from pathlib import Path

import anthropic

MODEL = os.environ.get("CLAUDE_MODEL", "claude-sonnet-5-5")
client = anthropic.Anthropic()

WEB_SEARCH = [{"type": "web_search_20250305", "name": "web_search", "max_uses": 8}]

# --------------------------------------------------------------------------- #
# Voice / format profile (edit freely)
# --------------------------------------------------------------------------- #
PROFILE = {
    "mp_name": "Brad Redekopp",
    "riding": "Saskatoon West",
    "party": "Conservative Party of Canada",
    "leader": "Pierre Poilievre",
    "closing_line": (
        "I hope this addresses your concerns and please do not hesitate "
        "to contact me in the future."
    ),
    "signoff": "Sincerely,\nBrad Redekopp, MP\nSaskatoon West",
    "tone": (
        "Formal, representative, principled and direct; accountable to constituents. "
        "Critical of Liberal government overreach, excessive taxation, red tape, and "
        "policy ambiguity. Substantive and specific, never vague or boilerplate."
    ),
    "themes": [
        "Commonsense solutions",
        "Personal freedoms (expression, religion)",
        "Fiscal responsibility; rewarding work and investment",
        "Resource sector advocacy",
        "Alignment with Conservative leadership under Pierre Poilievre",
    ],
}

# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #
def read_letter(path: Path) -> str:
    if path.suffix.lower() == ".eml":
        msg = BytesParser(policy=policy.default).parse(path.open("rb"))
        body = msg.get_body(preferencelist=("plain", "html"))
        text = body.get_content() if body else ""
        header = f"From: {msg['from']}\nSubject: {msg['subject']}\nDate: {msg['date']}\n\n"
        return header + text
    return path.read_text(encoding="utf-8", errors="replace")


def ask(system: str, user: str, tools=None, max_tokens: int = 4000) -> str:
    """Single call that transparently continues server-side tool pauses."""
    messages = [{"role": "user", "content": user}]
    for _ in range(6):
        kwargs = dict(model=MODEL, max_tokens=max_tokens, system=system, messages=messages)
        if tools:
            kwargs["tools"] = tools
        resp = client.messages.create(**kwargs)
        if resp.stop_reason == "pause_turn":
            messages.append({"role": "assistant", "content": resp.content})
            continue
        return "".join(b.text for b in resp.content if b.type == "text").strip()
    raise RuntimeError("Too many tool continuations.")


def parse_json(text: str) -> dict:
    text = re.sub(r"^```(?:json)?|```$", "", text.strip(), flags=re.M).strip()
    start, end = text.find("{"), text.rfind("}")
    return json.loads(text[start : end + 1])


# --------------------------------------------------------------------------- #
# Step 1 - Analyze the correspondence
# --------------------------------------------------------------------------- #
def analyze(letter: str) -> dict:
    system = (
        "You triage constituent correspondence for a Canadian MP's office. "
        "Return ONLY a JSON object, no prose."
    )
    user = f"""Analyze this letter and return JSON with these keys:
- sender_name (string; "Constituent" if unknown)
- sender_location (string or null; city/postal code if given)
- is_likely_constituent (true/false/"unknown" based on location clues)
- subject (short string)
- bill_or_policy (e.g. "Bill C-63", or null)
- key_concerns (list of strings)
- direct_questions (list of questions the sender explicitly asks)
- sender_stance (support / oppose / mixed / unclear)
- tone (calm / frustrated / urgent / hostile / etc.)
- needs_escalation (true if it mentions threats, self-harm, immigration/casework, or legal matters)
- research_queries (3-5 focused web search queries to understand the topic)

LETTER:
\"\"\"
{letter}
\"\"\""""
    return parse_json(ask(system, user, max_tokens=1500))


# --------------------------------------------------------------------------- #
# Step 2 - Research the topic on the web
# --------------------------------------------------------------------------- #
def research(analysis: dict) -> str:
    system = (
        "You are a parliamentary research assistant. Use web search to build an accurate, "
        "neutral, well-sourced briefing. Prefer primary sources: parl.ca / LEGISinfo, "
        "ourcommons.ca (Hansard, votes), the MP's own site and statements, the Conservative "
        "Party of Canada, government departments, and reputable news. "
        "Never state a fact you did not find; say 'not found' instead."
    )
    user = f"""Research this topic for a reply to a constituent.

Subject: {analysis.get('subject')}
Bill/policy: {analysis.get('bill_or_policy')}
Concerns raised: {analysis.get('key_concerns')}
Suggested queries: {analysis.get('research_queries')}

Produce a briefing with these sections:
1. WHAT IT IS - what the bill/policy does, current status in Parliament, key dates.
2. GOVERNMENT'S POSITION - how the government describes it.
3. CONSERVATIVE / OPPOSITION POSITION - documented statements, amendments, or votes
   by the Conservative caucus, Pierre Poilievre, and (if findable) Brad Redekopp. Quote
   nothing unless exact, and give the URL beside each claim.
4. CRITICISMS & RISKS - expert, civil-liberties, industry, or fiscal concerns.
5. SOURCES - list of URLs used.
Flag anything uncertain with [UNVERIFIED]."""
    return ask(system, user, tools=WEB_SEARCH, max_tokens=5000)


# --------------------------------------------------------------------------- #
# Step 3 - Draft the response
# --------------------------------------------------------------------------- #
def draft(letter: str, analysis: dict, brief: str, notes: str) -> str:
    p = PROFILE
    name = analysis.get("sender_name") or "Constituent"
    first_line = (
        f"Dear {name},\n\n"
        f"Thank you for writing to me as your Member of Parliament for {p['riding']} "
        f"regarding {analysis.get('bill_or_policy') or analysis.get('subject')}."
    )
    system = f"""You draft formal correspondence for {p['mp_name']}, {p['party']} MP for {p['riding']}.

VOICE: {p['tone']}
CORE THEMES (use only where genuinely relevant, never forced): {'; '.join(p['themes'])}

HARD RULES
- Use ONLY facts found in the RESEARCH BRIEF or the OFFICE POSITION NOTES. Do not invent
  votes, quotes, statistics, committee actions, or personal statements by the MP.
- If a needed fact (e.g. how the MP voted) is missing, insert a bracketed placeholder such as
  [STAFF: confirm Mr. Redekopp's vote on this bill] instead of guessing.
- Answer every direct question the constituent asked.
- Be respectful even if the sender is hostile. Acknowledge disagreement honestly.
- 350-550 words in the body. Short paragraphs. Clear, substantive policy points
  (a few can be short bulleted lines if it aids clarity).
- Stay on the constituent's topic. Do not add partisan attacks unrelated to it.
- Do NOT write a salutation, closing line, or sign-off; those are added separately.
"""
    user = f"""CONSTITUENT LETTER:
\"\"\"{letter}\"\"\"

ANALYSIS: {json.dumps(analysis, indent=2)}

RESEARCH BRIEF:
{brief}

OFFICE POSITION NOTES (authoritative, from the MP's office):
{notes or '(none provided)'}

Write ONLY the body paragraphs that follow the opening line:
"{first_line.splitlines()[-1]}" """
    body = ask(system, user, max_tokens=2000)

    return (
        f"{first_line}\n\n{body}\n\n{p['closing_line']}\n\n{p['signoff']}"
    )


# --------------------------------------------------------------------------- #
# Orchestration
# --------------------------------------------------------------------------- #
def process(path: Path, notes: str, outdir: Path) -> Path:
    print(f"[1/3] Analyzing {path.name} ...")
    letter = read_letter(path)
    analysis = analyze(letter)

    print(f"[2/3] Researching: {analysis.get('subject')} ...")
    brief = research(analysis)

    print("[3/3] Drafting response ...")
    reply = draft(letter, analysis, brief, notes)

    flags = []
    if analysis.get("is_likely_constituent") in (False, "unknown"):
        flags.append("Could not confirm sender lives in Saskatoon West.")
    if analysis.get("needs_escalation"):
        flags.append("Letter may need escalation (threat / casework / legal). Do not auto-reply.")
    if "[STAFF" in reply or "[UNVERIFIED" in reply or "[UNVERIFIED" in brief:
        flags.append("Contains items marked for staff verification.")

    stamp = datetime.date.today().isoformat()
    out = outdir / f"{path.stem}_DRAFT_{stamp}.md"
    out.write_text(
        "# DRAFT - NOT APPROVED FOR SENDING\n"
        "_Generated by an AI drafting tool. Verify all facts, votes and quotes against "
        "the sources below before sending._\n\n"
        f"**Flags:** {'; '.join(flags) if flags else 'none'}\n\n"
        "---\n\n## Proposed reply\n\n"
        f"{reply}\n\n"
        "---\n\n## Letter analysis\n\n```json\n"
        f"{json.dumps(analysis, indent=2)}\n```\n\n"
        "## Research brief & sources\n\n"
        f"{brief}\n",
        encoding="utf-8",
    )
    print(f"Saved -> {out}")
    return out


def main():
    ap = argparse.ArgumentParser(description="Draft MP replies to constituent letters.")
    ap.add_argument("input", help="Letter file (.txt/.md/.eml) or a folder of them")
    ap.add_argument("--notes", help="Office position notes file (markdown/text)")
    ap.add_argument("--out", default="drafts", help="Output folder (default: drafts)")
    args = ap.parse_args()

    if not os.environ.get("ANTHROPIC_API_KEY"):
        sys.exit("Set ANTHROPIC_API_KEY first.")

    notes = Path(args.notes).read_text(encoding="utf-8") if args.notes else ""
    outdir = Path(args.out)
    outdir.mkdir(parents=True, exist_ok=True)

    src = Path(args.input)
    files = (
        sorted(p for p in src.iterdir() if p.suffix.lower() in {".txt", ".md", ".eml"})
        if src.is_dir()
        else [src]
    )
    if not files:
        sys.exit("No letters found.")

    for f in files:
        try:
            process(f, notes, outdir)
        except Exception as e:  # keep batch going
            print(f"!! Failed on {f.name}: {e}")


if __name__ == "__main__":
    main()
