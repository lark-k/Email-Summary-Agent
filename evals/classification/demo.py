"""Small invented inputs for a policy smoke test or a full, local CPU model run."""

import numpy as np


def license_cases():
    examples = [
        (
            "Activation error",
            "My existing activation key is invalid. Please help me activate it.",
            0,
            "",
        ),
        (
            "Transfer to a new PC",
            "Please reset the activation on the old device for transfer.",
            1,
            "",
        ),
        ("Trial", "Please send me a free trial license to evaluate the product.", 2, ""),
        (
            "Renew existing license",
            "We would like to renew our subscription for another year.",
            3,
            "",
        ),
        (
            "Invoice",
            "Please send a corrected invoice with our billing address.",
            4,
            "Invoice( New)",
        ),
        ("Installation", "Can you help me install this application?", 4, "Tech support"),
        ("Quotation", "Can you send us a quotation for a new purchase?", 4, "Quote"),
    ]
    training = [
        dict(
            subject=title,
            opening=f"{body} Reference {i}.",
            replies=[],
            label=code,
            fold=i,
            subtype=subtype,
        )
        for i in range(5)
        for title, body, code, subtype in examples
    ]
    return training, [
        dict(subject="Trial request", opening="Please send a free trial license.", replies=[]),
        dict(
            subject="Reset",
            opening="I need to transfer the license to my new PC.",
            replies=["Please reset the old device."],
        ),
    ]


def platform_cases():
    examples = [
        (0, "Desktop support", "The desktop app crashes when I save my work. Please help."),
        (
            1,
            "Server support",
            "Our enterprise server fails to start and the service returns an error.",
        ),
        (
            5,
            "Renewal invoice",
            "Please issue an invoice for the renewal of our existing subscription.",
        ),
        (6, "Invoice", "I have approved the new purchase. Please issue the first invoice."),
        (7, "Product question", "Can the product import files from other document scanners?"),
        (9, "Renewal quote", "Please send a quotation to renew our current plan for another year."),
        (10, "Request for quote", "We need a price quote for a new purchase of ten seats."),
        (11, "Product demo", "Please schedule an online demonstration for our team next week."),
        (12, "Meeting cancelled", "Office closed on Friday. See you next week."),
        (12, "Delivery notice", "A parcel arrived in the mailroom this morning."),
    ]
    training = []
    for team in ("Lake", "Oak", "Sky", "Forest", "Bay", "Park", "Brook", "Hill"):
        for label, title, body in examples:
            group = len(training)
            training.append(
                dict(
                    subject=title,
                    messages=[{"opening": f"{body} {team} team."}],
                    key=f"sample-{group}",
                    label=label,
                    group=group,
                )
            )
    return training, [
        dict(
            key="new-a",
            subject="Product information",
            messages=[
                {"opening": "Could you tell me about your software?"},
                {"opening": "Please schedule a product demonstration for our team next week."},
            ],
        ),
        dict(
            key="new-b",
            subject="Invoice",
            locked=True,
            messages=[{"opening": "Please issue an invoice for the purchase."}],
        ),
    ]


def license_policy():
    """Fixed synthetic scores exercise the named review heads without a checkpoint."""
    from .license import routing
    from .license.settings import CFG

    initial = np.array([2, 4, 3, 4])
    flags = {k: np.zeros(len(initial), bool) for k in routing.FEATURES}
    flags["request_priceask"][0] = True
    flags["title_order"][1] = flags["start_order"][1] = True
    flags["last_decline"][2] = True
    flags["start_send"][3] = True
    scores = {k: np.ones(len(initial)) for k in routing.HEADS}
    scores["trial"][0] = -1
    result = routing.apply(initial, flags, np.array([False, False, True, True]), scores)
    np.testing.assert_array_equal(result, [4, 3, 4, 3])
    return [CFG["labels"][i] for i in result]


def platform_policy():
    """Supply simulated ensemble scores to the real admission and follow-up policies."""
    from .platform import admission, features, followup, intent, markers, prompts, rival
    from .platform.settings import CFG, CODES

    first, later, current, row, turn = features.windows(platform_cases()[1][:1])

    def scores(docs, code, match, follow):
        p = np.full((20, 1, 12), 0.001)
        p[:, :, code] = 0.989
        votes = {"fit": np.full((20, 1), match), "p": p}

        def uniform(questions):
            return np.array(
                [
                    [
                        v
                        for q in questions.values()
                        for v in [1 / len(q["criteria"])] * len(q["criteria"])
                    ]
                ]
            )

        extra = dict(
            flags=np.stack([intent.cue(d)["flags"] for d in docs]),
            markers=markers.production(docs),
            language=uniform(prompts.PROMPT),
            questions=uniform(prompts.QUESTIONS),
        )
        offsets = {k: np.zeros((1, 12)) for k in rival.NAMES}
        side = {k + "_stack": np.full((1, 8), 1 / 8) for k in ("request", "mixed", "purchase")}
        return admission.score(votes, extra, offsets, side, ["synthetic-a"], follow=follow)

    start = scores(first, 7, 0.5, False)
    update = scores(later, 11, 0.999, True)
    seq = admission.sequence(start, update, row, turn, features.latest(current))
    result = followup.replay(seq, CFG["settings"])
    np.testing.assert_array_equal(result["code"], [11])
    return dict(
        first=CODES[start["code"][0]],
        latest=CODES[result["code"][0]],
        automatic=bool(result["auto"][0]),
    )


def run(task, models, jobs):
    result = {"mode": "synthetic_policy" if models is None else "synthetic_training"}
    if task in ("both", "license"):
        from .license.run import run as run_license

        result["license"] = (
            license_policy() if models is None else run_license(*license_cases(), models, jobs)
        )
    if task in ("both", "platform"):
        from .platform.run import run as run_platform

        result["platform"] = (
            platform_policy() if models is None else run_platform(*platform_cases(), models, jobs)
        )
    return result


def examples(destination):
    """Write self-contained sample training and inference files to a new directory."""
    import json

    destination.mkdir(parents=True, exist_ok=False)
    counts = {}
    for task, create in [("license", license_cases), ("platform", platform_cases)]:
        for kind, rows in zip(("train", "input"), create(), strict=True):
            name = f"{task}-{kind}.jsonl"
            with (destination / name).open("x", encoding="utf8", newline="\n") as stream:
                for row in rows:
                    print(json.dumps(row, ensure_ascii=False), file=stream)
            counts[name] = len(rows)
    return counts
