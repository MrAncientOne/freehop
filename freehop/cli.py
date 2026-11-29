"""`./rl` command line. Every command prints JSON on stdout; exit codes are in common.py."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .common import EXIT_OK, EXIT_VERDICT_FAIL, RLError, die, emit


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="rl", description="freehop proof-of-concept tools")
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("doctor", help="check tools, guard, lab devices, pending human steps")
    s = sub.add_parser("where", help="which mode an allowlisted device is in")
    s.add_argument("device")

    # jobs and decisions
    j = sub.add_parser("job", help="job state")
    js = j.add_subparsers(dest="jcmd", required=True)
    x = js.add_parser("new"); x.add_argument("job"); x.add_argument("--device", required=True)
    x.add_argument("--image"); x.add_argument("--note", default="")
    js.add_parser("list")
    x = js.add_parser("status"); x.add_argument("job")
    x = js.add_parser("step"); x.add_argument("job"); x.add_argument("step")
    x.add_argument("--note", required=True)
    x = js.add_parser("set"); x.add_argument("job"); x.add_argument("key"); x.add_argument("value")

    d = sub.add_parser("decide", help="record a decision before acting")
    d.add_argument("job"); d.add_argument("--question", required=True)
    d.add_argument("--option", action="append", required=True, dest="options")
    d.add_argument("--choice", required=True); d.add_argument("--reason", required=True)
    d.add_argument("--action", required=True); d.add_argument("--input", action="append", dest="inputs", default=[])
    d.add_argument("--feature")
    d.add_argument("--scope", choices=["generic", "family", "device"],
                   help="required for package-change/rule: generic first, device last resort")
    d.add_argument("--why-not-general", help="required with --scope device")
    o = sub.add_parser("outcome", help="record what a decision led to")
    o.add_argument("job"); o.add_argument("decision"); o.add_argument("--result", required=True)
    o.add_argument("--evidence", action="append", default=[]); o.add_argument("--note", default="")
    h = sub.add_parser("human", help="request a human step (exits 3)")
    h.add_argument("job"); h.add_argument("what")
    h = sub.add_parser("human-done", help="(human) mark the pending step done")
    h.add_argument("job"); h.add_argument("note")

    # device read side
    s = sub.add_parser("snapshot", help="Tier-0 structural snapshot")
    s.add_argument("device"); s.add_argument("--label", required=True)
    s.add_argument("--passive", action="store_true", help="skip the active probes (read-only only)")
    s = sub.add_parser("diff", help="compare snapshots; exit 4 on FAIL")
    s.add_argument("device"); s.add_argument("baseline"); s.add_argument("candidate")
    lg = sub.add_parser("logs", help="collect or filter logs")
    ls = lg.add_subparsers(dest="lcmd", required=True)
    x = ls.add_parser("collect"); x.add_argument("device"); x.add_argument("--label", default="run")
    x = ls.add_parser("boot"); x.add_argument("device"); x.add_argument("--seconds", type=int, default=180)
    x = ls.add_parser("filter"); x.add_argument("file")

    # firmware / image / package
    f = sub.add_parser("firmware", help="stock firmware intake")
    fs = f.add_subparsers(dest="fcmd", required=True)
    x = fs.add_parser("extract"); x.add_argument("device"); x.add_argument("path")
    x = fs.add_parser("dossier"); x.add_argument("device")
    im = sub.add_parser("image", help="inspect a GSI image")
    ims = im.add_subparsers(dest="icmd", required=True)
    x = ims.add_parser("classify"); x.add_argument("path")
    r = sub.add_parser("rules", help="quirk rules")
    rs = r.add_subparsers(dest="rcmd", required=True)
    rs.add_parser("check")
    x = rs.add_parser("apply"); x.add_argument("device")
    ov = sub.add_parser("overlay", help="build RRO overlays")
    ovs = ov.add_subparsers(dest="ocmd", required=True)
    x = ovs.add_parser("framework-res"); x.add_argument("device"); x.add_argument("image")
    x = ovs.add_parser("build"); x.add_argument("device"); x.add_argument("name")
    x = ovs.add_parser("from-diff", help="generic fix: stock-value overlays for regressed resources")
    x.add_argument("device"); x.add_argument("--diff")
    s = sub.add_parser("inject", help="inject the device package into a GSI image (data only)")
    s.add_argument("job"); s.add_argument("image")

    # device write side (guarded)
    s = sub.add_parser("flash", help="flash an allowlisted partition in fastbootd")
    s.add_argument("job"); s.add_argument("partition"); s.add_argument("image")
    s.add_argument("--decision", required=True)
    s = sub.add_parser("wipe", help="wipe userdata in fastbootd"); s.add_argument("job")
    s.add_argument("--decision", required=True)
    s = sub.add_parser("download-check", help="Samsung: enter download mode, read the PIT (Heimdall)")
    s.add_argument("job")
    s = sub.add_parser("download-flash", help="Samsung: flash recovery or vbmeta in download mode")
    s.add_argument("job"); s.add_argument("partition", choices=["recovery", "vbmeta"])
    s.add_argument("--decision", required=True)
    s.add_argument("--source", required=True, choices=["stock", "published", "vbmeta-off"])
    s.add_argument("--url"); s.add_argument("--sha256")
    s.add_argument("--reboot", action="store_true",
                   help="reboot to Android afterwards (default for recovery: stay, boot into it)")
    s = sub.add_parser("download-verify", help="after a recovery flash: in recovery? fastbootd works?")
    s.add_argument("job")
    s = sub.add_parser("reboot"); s.add_argument("device"); s.add_argument("target")
    s = sub.add_parser("wait-boot"); s.add_argument("device"); s.add_argument("--timeout", type=int, default=600)

    # pipeline stages (same functions the MCP server exposes)
    s = sub.add_parser("status", help="stage view: health, jobs, exact job state and next step")
    s.add_argument("job", nargs="?")
    s = sub.add_parser("prepare", help="stage: apply rules + inject the package"); s.add_argument("job")
    s = sub.add_parser("deploy", help="stage: fastbootd, flash, wipe?, reboot, wait-boot, logs on "
                       "failure. Blocks until done: run it as a background command")
    s.add_argument("job"); s.add_argument("--flash-decision", required=True)
    s.add_argument("--wipe-decision"); s.add_argument("--boot-timeout", type=int, default=900)
    s = sub.add_parser("evaluate", help="stage: snapshot candidate + diff vs baseline; exit 4 on FAIL")
    s.add_argument("job")
    s = sub.add_parser("investigate", help="stage: evidence bundle for one regressed fact")
    s.add_argument("job"); s.add_argument("fact")

    g = sub.add_parser("guided", help="human-in-the-loop tests, one at a time")
    gs = g.add_subparsers(dest="gcmd", required=True)
    x = gs.add_parser("next"); x.add_argument("job"); x.add_argument("--label")
    x = gs.add_parser("record", help="record one test (or several: TEST=RESULT ...)")
    x.add_argument("job"); x.add_argument("results", nargs="+", help="AUD-02=pass TEL-03=fail ...")
    x.add_argument("--note", default="", help="note for the failures"); x.add_argument("--label")
    x = gs.add_parser("start-soak"); x.add_argument("job")
    x = gs.add_parser("finish-soak"); x.add_argument("job"); x.add_argument("--label")
    gs.add_parser("list", help="every guided test and the requirement map")
    c = sub.add_parser("coverage", help="the coverage map: status, report, propose, accept")
    cs = c.add_subparsers(dest="ccmd", required=True)
    x = cs.add_parser("status"); x.add_argument("job"); x.add_argument("--label")
    cs.add_parser("report", help="compression view, unused checks, checks never seen on a real phone")
    x = cs.add_parser("seen", help="after a real run: record which checks parsed on this platform")
    x.add_argument("job")
    x = cs.add_parser("draft-issue", help="draft the issue for a regression (a person files it)")
    x.add_argument("job"); x.add_argument("file", help="JSON: title, symptom, stock_behaviour, proposal, "
                                                      "evidence_paths, workaround, sources")
    x = cs.add_parser("propose", help="new requirement from a JSON file, for an APPROVED issue")
    x.add_argument("file"); x.add_argument("--issue", type=int, required=True)
    x.add_argument("--device", help="scrub this device's serial from fixtures")
    x = cs.add_parser("accept"); x.add_argument("id")
    x = cs.add_parser("verify", help="HUMAN ONLY: confirm on real hardware with real builds")
    x.add_argument("id"); x.add_argument("--job", required=True)
    x.add_argument("--broken", required=True, help="candidate label of the build showing the problem")
    x.add_argument("--fixed", help="candidate label of the build with the fix")
    x.add_argument("--no-fix", action="store_true", help="detector only, no fix yet")
    x = cs.add_parser("pr", help="open the pull request (only after a human verification)")
    x.add_argument("id"); x.add_argument("--base", default="main"); x.add_argument("--dry-run", action="store_true")
    t = sub.add_parser("tools", help="fetch verified external tools into tools/vendor/")
    ts = t.add_subparsers(dest="tcmd", required=True)
    ts.add_parser("list")
    x = ts.add_parser("fetch"); x.add_argument("names", nargs="*",
                                               help="default: platform-tools payload-dumper-go avbtool build-tools f2fs-tools")

    s = sub.add_parser("refs", help="clone reference sources into refs/")
    s.add_argument("names", nargs="*")
    s = sub.add_parser("report", help="write jobs/<job>/REPORT.md"); s.add_argument("job")

    a = p.parse_args(argv)
    try:
        return _dispatch(a)
    except RLError as e:
        die(e)
    return EXIT_OK


def _dispatch(a) -> int:
    from . import job as jobs
    if a.cmd == "doctor":
        from .misc import doctor
        r = doctor(); emit(r); return EXIT_OK if r["ok"] else 1
    if a.cmd == "where":
        from .device import where
        emit(where(a.device)); return EXIT_OK
    if a.cmd == "job":
        if a.jcmd == "new":
            emit(jobs.new(a.job, a.device, a.image, a.note))
        elif a.jcmd == "list":
            emit(jobs.list_jobs())
        elif a.jcmd == "status":
            st = jobs.load(a.job)
            st["decisions"] = [{"id": x["id"], "action": x["action"], "choice": x["choice"],
                                "outcome": (x.get("outcome") or {}).get("result")}
                               for x in jobs.decisions(a.job)]
            emit(st)
        elif a.jcmd == "step":
            emit(jobs.set_step(a.job, a.step, a.note))
        elif a.jcmd == "set":
            emit(jobs.set_field(a.job, a.key, a.value))
        return EXIT_OK
    if a.cmd in ("download-check", "download-flash", "download-verify"):
        from . import download
        if a.cmd == "download-check":
            emit(download.check(a.job))
        elif a.cmd == "download-verify":
            emit(download.verify(a.job))
        else:
            src = {"kind": a.source, "url": a.url, "sha256": a.sha256}
            reboot = a.reboot or a.partition != "recovery"
            emit(download.flash(a.job, a.partition, src, a.decision, reboot))
        return EXIT_OK
    if a.cmd == "decide":
        emit(jobs.decide(a.job, question=a.question, options=a.options, choice=a.choice,
                         reason=a.reason, action=a.action, inputs=a.inputs, feature=a.feature,
                         scope=a.scope, why_not_general=a.why_not_general))
        return EXIT_OK
    if a.cmd == "outcome":
        emit(jobs.outcome(a.job, a.decision, a.result, a.evidence, a.note)); return EXIT_OK
    if a.cmd == "human":
        jobs.human(a.job, a.what)
    if a.cmd == "human-done":
        emit(jobs.human_done(a.job, a.note)); return EXIT_OK
    if a.cmd == "snapshot":
        from .snapshot import capture
        emit(capture(a.device, a.label, active=not a.passive)); return EXIT_OK
    if a.cmd == "diff":
        from .diff import run_diff, summary_lines
        r = run_diff(a.device, a.baseline, a.candidate)
        print("\n".join(summary_lines(r)), file=sys.stderr)
        emit({k: r[k] for k in ("verdict", "regressions", "excepted", "unknown", "written")})
        return EXIT_OK if r["verdict"] == "PASS" else EXIT_VERDICT_FAIL
    if a.cmd == "logs":
        from . import logs
        if a.lcmd == "collect":
            emit(logs.collect(a.device, a.label))
        elif a.lcmd == "boot":
            emit(logs.capture_boot(a.device, a.seconds))
        else:
            text = Path(a.file).read_text(errors="replace")
            print(logs.summary_md(logs.filter_text(text), a.file))
        return EXIT_OK
    if a.cmd == "firmware":
        from . import dossier
        emit(dossier.extract(a.device, Path(a.path)) if a.fcmd == "extract" else dossier.build(a.device))
        return EXIT_OK
    if a.cmd == "image":
        from .common import WORK, stamp
        from .image import ImageView, classify, prepare_raw
        raw = prepare_raw(Path(a.path), WORK / "classify" / stamp())
        emit(classify(ImageView(raw))); return EXIT_OK
    if a.cmd == "rules":
        from . import rules
        emit({"rules": [r["id"] for r in rules.load_rules()]} if a.rcmd == "check"
             else rules.apply(a.device))
        return EXIT_OK
    if a.cmd == "overlay":
        from . import overlay
        if a.ocmd == "framework-res":
            emit(overlay.framework_res(a.device, Path(a.image)))
        elif a.ocmd == "from-diff":
            emit(overlay.stock_value_overlays(a.device, Path(a.diff) if a.diff else None))
        else:
            emit(overlay.build(a.device, a.name))
        return EXIT_OK
    if a.cmd == "inject":
        from .inject import run_inject
        st = jobs.load(a.job)
        emit(run_inject(a.job, st["device"], Path(a.image))); return EXIT_OK
    if a.cmd == "flash":
        from .flash import flash
        emit(flash(a.job, a.partition, Path(a.image), a.decision)); return EXIT_OK
    if a.cmd == "wipe":
        from .flash import wipe
        emit(wipe(a.job, a.decision)); return EXIT_OK
    if a.cmd == "reboot":
        from .flash import reboot
        emit(reboot(a.device, a.target)); return EXIT_OK
    if a.cmd == "wait-boot":
        from .flash import wait_boot
        r = wait_boot(a.device, a.timeout); emit(r)
        return EXIT_OK if r["result"] == "booted" else EXIT_VERDICT_FAIL
    if a.cmd in ("status", "prepare", "deploy", "evaluate", "investigate"):
        from . import stages
        if a.cmd == "status":
            emit(stages.status(a.job)); return EXIT_OK
        if a.cmd == "prepare":
            emit(stages.prepare(a.job)); return EXIT_OK
        if a.cmd == "deploy":
            r = stages.run_deploy_blocking(a.job, a.flash_decision, a.wipe_decision, a.boot_timeout)
            emit(r)
            return EXIT_OK if r.get("state") == "done" and \
                (r.get("result") or {}).get("boot", {}).get("result") == "booted" else EXIT_VERDICT_FAIL
        if a.cmd == "evaluate":
            r = stages.evaluate(a.job); emit(r)
            return EXIT_OK if r["verdict"] == "PASS" else EXIT_VERDICT_FAIL
        emit(stages.investigate(a.job, a.fact)); return EXIT_OK
    if a.cmd == "guided":
        from . import stages
        if a.gcmd == "next":
            emit(stages.guided_next(a.job, a.label))
        elif a.gcmd == "record":
            res = {}
            for item in a.results:
                tid, _, r = item.partition("=")
                res[tid] = {"result": r, "note": a.note if r == "fail" else ""}
            emit(stages.guided_record(a.job, res, a.label))
        elif a.gcmd == "start-soak":
            emit(stages.soak_start(a.job))
        elif a.gcmd == "finish-soak":
            emit(stages.soak_finish(a.job, a.label))
        else:
            from . import coverage, guided
            emit({"tests": [{k: t[k] for k in ("id", "area", "title")} for t in guided.TESTS],
                  "requirements": {k: {"text": v[0], "level": v[1], "checks": v[3]}
                                   for k, v in coverage.REQUIREMENTS.items()}})
        return EXIT_OK
    if a.cmd == "coverage":
        from . import coverage, stages
        if a.ccmd == "status":
            emit(stages.coverage_status(a.job, a.label))
        elif a.ccmd == "report":
            emit(coverage.report())
        elif a.ccmd == "seen":
            emit(coverage.record_seen(a.job))
        elif a.ccmd == "accept":
            emit(coverage.accept(a.id))
        elif a.ccmd == "draft-issue":
            import json as _j
            from .governance import draft_issue
            spec = _j.loads(Path(a.file).read_text())
            emit(draft_issue(a.job, **spec))
        elif a.ccmd == "verify":
            from . import verify
            emit(verify.verify(a.id, a.job, a.broken, a.fixed, a.no_fix))
        elif a.ccmd == "pr":
            from . import verify
            emit(verify.pr(a.id, a.base, a.dry_run))
        else:
            import json as _j
            spec = _j.loads(Path(a.file).read_text())
            fx = {n: Path(p).read_text(errors="replace") for n, p in spec.pop("fixtures", {}).items()}
            from .common import lab_device
            serials = [lab_device(a.device)["serial"]] if a.device else []
            emit(coverage.propose(spec["requirement"], fx, spec.get("new_sources"), serials, a.issue))
        return EXIT_OK
    if a.cmd == "tools":
        from . import tools
        if a.tcmd == "list":
            emit(tools.listing()); return EXIT_OK
        r = tools.fetch(a.names); emit(r)
        return EXIT_OK if not any(str(v).startswith("FAILED") for v in r.values()) else 1
    if a.cmd == "refs":
        from .misc import refs_fetch
        emit(refs_fetch(a.names)); return EXIT_OK
    if a.cmd == "report":
        from .misc import report
        emit(report(a.job)); return EXIT_OK
    raise RLError(f"unhandled command {a.cmd}")
