"""The bars of a choice-type question's results (shared by the live view and the final summary)."""


def tally(question, correct, submissions):
    """The bars for a choice-type question: {"labels", "counts", "good"} (good = indexes of the right bars).

    `submissions` are the decoded JSON lists. mcq/msq: one bar per option; slider: one bar per value from
    min to max; order: two bars (right order / other order). None for free response.
    """
    kind = question["type"]
    if kind in ("mcq", "msq"):
        labels, counts = list(question["options"]), [0] * len(question["options"])
        for sub in submissions:
            for i in sub:
                counts[i] += 1
        return {"labels": labels, "counts": counts, "good": list(correct)}
    if kind == "slider":
        lo, hi = question["options"]
        counts = [0] * (hi - lo + 1)
        for sub in submissions:
            counts[sub[0] - lo] += 1
        return {"labels": [str(v) for v in range(lo, hi + 1)], "counts": counts, "good": [correct[0] - lo]}
    if kind == "order":
        right = sum(1 for sub in submissions if list(sub) == list(correct))
        return {"labels": ["Correct order", "Other order"], "counts": [right, len(submissions) - right],
                "good": [0]}
    return None
