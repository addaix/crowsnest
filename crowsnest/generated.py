"""One loop for the texts a model makes: ask for what is out of date, keep what comes back.

The action lines (:mod:`crowsnest.actions`), the questions' gists and pairings
(:mod:`crowsnest.gists`) and the half-page answers (:mod:`crowsnest.halves`) are made alike:
each has a store key, a revision of what it is made from, a brief for the model and a rule
for what of the answer is kept. A caller says those four for each :class:`Job`, in the
order they matter; :func:`refresh` does the rest. The digest's cards
(:mod:`crowsnest.cards`) have a loop of their own: whether one is out of date is known only
after a fetch, and a failed fetch is a case of its own.

>>> store = {"a": {"rev": "1"}}
>>> jobs = [Job("a", "1", dict), Job("b", "1", lambda: {"text": "b"})]
>>> got = refresh(jobs, store=store, synthesiser=lambda brief: {"line": brief["text"] * 2},
...               kept=lambda job, answer: {"line": answer["line"]}, limit=5)
>>> got["made"], got["current"], store["b"]["line"]
(1, 1, 'bb')
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, MutableMapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timezone

#: How many times a job is asked about at once, unless the caller says more.
DFLT_WORKERS = 1


@dataclass(frozen=True)
class Job:
    """One text to have: where it is kept, what it is made from, and how to ask for it."""

    #: Its key in the store.
    key: str
    #: The revision of what it is made from: another one, and it is made again.
    rev: str
    #: What the model is shown, built only when the job is asked about.
    brief: Callable[[], Mapping]
    #: Whatever ``kept`` needs to judge the answer by.
    about: object = None


def refresh(
    jobs: Iterable[Job],
    *,
    store: MutableMapping[str, dict],
    synthesiser: Callable[[Mapping], Mapping],
    kept: Callable[[Job, Mapping], Mapping],
    limit: int,
    workers: int = DFLT_WORKERS,
    now: datetime | None = None,
    due: Callable[[Mapping, datetime], bool] = lambda doc, now: False,
    failed_doc: Callable[[Mapping, datetime], Mapping] | None = None,
) -> dict:
    """Ask about the first ``limit`` jobs whose stored document is for another revision,
    ``workers`` at a time, and store what ``kept(job, answer)`` keeps with the revision,
    the model's name and the time.

    ``due(doc, now)`` makes a current document asked about again (one that records a
    failure long enough ago). A synthesiser that fails leaves the store as it was, or
    stores ``failed_doc(stored document, now)``. One that is skipped for the run's time
    budget (:class:`~crowsnest.actions.GenerationSkipped`) is no failure of the job: nothing
    is stored and it is ``waiting``, for the next run to ask at once (#401).

    Returns the counts ``{"made", "failed", "current", "waiting"}``.
    """
    from crowsnest.actions import GenerationSkipped

    now = datetime.now(timezone.utc) if now is None else now
    todo, current = [], 0
    for job in jobs:
        doc = store.get(job.key) or {}
        if doc.get("rev") == job.rev and not due(doc, now):
            current += 1
        else:
            todo.append(job)

    failure, skipped = object(), object()

    def ask(job: Job):
        try:
            answer = synthesiser(job.brief())
        except GenerationSkipped:
            return skipped
        except Exception:  # noqa: BLE001 -- a model or CLI failing must not fail the page
            return failure
        return answer if isinstance(answer, Mapping) else failure

    batch = todo[: max(0, limit)]
    stamp = now.astimezone(timezone.utc).isoformat(timespec="seconds")
    made = failed = 0
    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        # stored as each answer comes: a run stopped half way keeps what it paid for
        for job, answer in zip(batch, pool.map(ask, batch), strict=True):
            if answer is skipped:
                continue
            if answer is failure:
                failed += 1
                if failed_doc is not None:
                    before = store.get(job.key) or {}
                    store[job.key] = {**failed_doc(before, now), "rev": job.rev}
                continue
            store[job.key] = {
                **kept(job, answer),
                "rev": job.rev,
                "made_at": stamp,
                "model": str(answer.get("model") or ""),
            }
            made += 1
    return {
        "made": made,
        "failed": failed,
        "current": current,
        "waiting": len(todo) - made - failed,
    }
