"""A scripted question writer for quiz and exam tests: builds slot answers from the passages it is shown."""

from __future__ import annotations

from ai1_fakes import passages_in, slots_in

DISTRACTORS = ["Glucose is produced in the cell nucleus.", "Oxygen is consumed by the Calvin cycle.",
               "Chlorophyll reflects only red light.", "Ribosomes store chemical energy as starch."]


def writer(mutate=None):
    """mutate(slot_dict, question, call_number) may damage a question to test rejection and regeneration."""
    state = {"calls": 0}

    def script(system, user, schema):
        state["calls"] += 1
        sentences = [(n, i, s) for n, _, ss in passages_in(user) for i, s in enumerate(ss, start=1) if len(s) >= 30]
        questions = []
        for k, slot in enumerate(slots_in(user)):
            # Retries move to sentences the first round did not use (as a model told to avoid them would).
            n, i, sentence = sentences[(slot["slot"] - 1 + 5 * (state["calls"] - 1)) % len(sentences)]
            # Only the slot type's fields, as the per-type schema allows.
            q = {"slot": slot["slot"], "stem": "", "hint": "Think about where this happens in the cell.",
                 "explanation": sentence, "evidence": [{"passage": n, "sentences": [i]}]}
            if slot["type"] == "mcq":
                q["stem"] = f"Which statement is supported by the course material? (item {slot['slot']}, round {state['calls']})"
                q["choices"] = [sentence, *DISTRACTORS[:3]]
                q["correct_choice"], q["correct_answer_text"] = 0, sentence
            elif slot["type"] == "true_false":
                q["statement_is_true"] = slot["target"]
                q["stem"] = sentence if slot["target"] else sentence.replace(" in ", " outside ", 1).replace(" the ", " no ", 1)
            else:
                q["stem"] = f"Explain this process in your own words (item {slot['slot']}, round {state['calls']})."
                q["model_answer"], q["rubric"] = sentence, "Names the process and where it happens."
            if mutate:
                mutate(slot, q, state["calls"])
            questions.append(q)
        return {"questions": questions}

    return script
