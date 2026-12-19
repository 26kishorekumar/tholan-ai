"""Provider-independent AI layer. AI is used ONLY for drafting/explanatory text (never statistics or references)
and only when the researcher configures a provider.  Dataset contents are never sent."""
import os

import requests

SYSTEM = ("You are THOLAN, a careful medical-research methodology assistant. Never invent references, DOIs, PMIDs, "
          "statistics, ethics approvals or data. If information is missing, say so. Label uncertainty. Be concise.")


class NullProvider:
    name = "none"

    def complete(self, system, prompt, max_tokens=900):
        raise RuntimeError("No AI provider configured")


class AnthropicProvider:
    name = "anthropic"

    def __init__(self):
        self.key = os.environ["ANTHROPIC_API_KEY"]
        self.model = os.environ.get("ANTHROPIC_MODEL", "claude-sonnet-5-5")

    def complete(self, system, prompt, max_tokens=900):
        r = requests.post("https://api.anthropic.com/v1/messages", timeout=90,
                          headers={"x-api-key": self.key, "anthropic-version": "2023-06-01", "content-type": "application/json"},
                          json={"model": self.model, "max_tokens": max_tokens, "system": system,
                                "messages": [{"role": "user", "content": prompt}]})
        r.raise_for_status()
        return "".join(b.get("text", "") for b in r.json()["content"])


class OpenAIProvider:
    name = "openai"

    def __init__(self):
        self.key = os.environ["OPENAI_API_KEY"]
        self.model = os.environ.get("OPENAI_MODEL", "gpt-4o-mini")

    def complete(self, system, prompt, max_tokens=900):
        r = requests.post("https://api.openai.com/v1/chat/completions", timeout=90,
                          headers={"Authorization": f"Bearer {self.key}"},
                          json={"model": self.model, "max_tokens": max_tokens,
                                "messages": [{"role": "system", "content": system}, {"role": "user", "content": prompt}]})
        r.raise_for_status()
        return r.json()["choices"][0]["message"]["content"]


def get_provider():
    pref = os.environ.get("THOLAN_AI_PROVIDER", "").lower()
    if pref == "anthropic" or (not pref and os.environ.get("ANTHROPIC_API_KEY")):
        return AnthropicProvider()
    if pref == "openai" or (not pref and os.environ.get("OPENAI_API_KEY")):
        return OpenAIProvider()
    return NullProvider()


def offline_question_help(title, question, pico):
    return ("AI provider not configured (set ANTHROPIC_API_KEY or OPENAI_API_KEY), so here is a structured checklist instead:\n\n"
            "PICO/PECO framing\n- Population: " + (pico.get("population") or "specify who, where, when") +
            "\n- Intervention/Exposure: " + (pico.get("exposure") or "specify") +
            "\n- Comparator: " + (pico.get("comparator") or "specify or state 'none'") +
            "\n- Outcome: " + (pico.get("outcome") or "specify primary outcome + how measured") +
            "\n\nFINER check: Feasible (sample, time, cost)? Interesting? Novel (search PubMed first)? Ethical (approval)? Relevant?"
            "\nAlso define: primary/secondary objectives, operational definitions, likely confounders, eligibility criteria.")


def refine_question(title, question, pico, objectives):
    prov = get_provider()
    if prov.name == "none":
        return {"provider": "none", "text": offline_question_help(title, question, pico)}
    prompt = (f"Title: {title}\nQuestion: {question}\nObjectives: {objectives}\nPICO notes: {pico}\n\n"
              "1) Suggest a sharper, answerable research question and PICO/PECO statement. 2) Likely confounders. "
              "3) Feasibility/bias concerns. 4) Missing information the researcher must supply. "
              "Do not cite literature or invent numbers.")
    return {"provider": prov.name, "text": prov.complete(SYSTEM, prompt)}
