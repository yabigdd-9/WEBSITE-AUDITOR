"""Read-only review of the authoritative queue. No browser, mail or AI access."""

import html
import json
import os
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

from scripts.cloud_discovery import canonical_domain
from scripts.report_vault import write_encrypted


def concept(domain):
    """Self-contained preview. No untrusted text enters script or markup."""
    safe = html.escape(domain)
    return f"""<!doctype html><html lang="en"><meta charset=utf-8>
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; form-action 'none'; base-uri 'none'">
<title>Proposed search preview</title>
<style>
*{{box-sizing:border-box}}body{{background:#f4f3ed;color:#142f30;margin:7vh auto;padding:0 6%;max-width:830px;font:17px/1.5 system-ui;overflow-wrap:anywhere}}
small{{font-weight:700;letter-spacing:.12em;color:#08645a}}
h1{{font: normal clamp(36px,6vw,58px)/1.06 Georgia;margin:18px 0}}
section{{background:white;border-radius:18px;padding:26px;margin:28px 0;border:1px solid #dbded6}}
h2{{color:#234eaa;font:24px system-ui;margin:7px 0}}p{{margin:8px 0}}
textarea{{display:block;margin:10px 0;width:100%;border:1px solid #59817e;border-radius:10px;padding:14px;font:inherit;color:inherit}}
output{{display:block;white-space:pre-wrap}}footer{{margin-top:24px;font-size:14px}}
</style>
<small>PROPOSED CONCEPT &nbsp; / &nbsp; SEARCH</small>
<h1>What will visitors see?</h1>
<p>Try a short introduction for {safe}. Include the service, location and a useful next step.</p>
<section><small>ILLUSTRATIVE RESULT</small><h2>{safe}</h2>
<output id="preview" aria-live="polite"></output></section>
<label for="copy"><b>Page description</b></label>
<textarea id="copy" rows="3" maxlength="320" placeholder="Describe the page in your own words"></textarea>
<span id="count"></span>
<footer>Independent mock-up. Search engines may show different text. Nothing is saved or published.</footer>
<script>
const field=document.querySelector('textarea');
function update(){{
document.querySelector('output').textContent=field.value.trim()||'Your description will appear here.';
document.querySelector('#count').textContent=field.value.length+' characters';
}}
field.addEventListener('input',update);update();
</script></html>"""


def assess(p):
    if p.get("status") != "complete" or p.get("suppressed", False) is not False:
        return {"decision": "excluded"}
    audit = p.get("audit") or {}
    domain = canonical_domain(p["domain"])
    if audit.get("domain") != domain or str(audit.get("status")).lower() != "complete":
        return {"decision": "audit_mismatch"}
    for f in audit.get("findings", []):
        if f.get("defect_key") != "missing_meta_description":
            continue
        url = urlsplit(f.get("source_url") or "")
        if not (
            url.scheme == "https"
            and url.hostname
            and canonical_domain(url.hostname) == domain
            and not url.username
            and f.get("evidence_ref")
            and f.get("finding_id")
            and f.get("confidence") == "observed"
            and f.get("evidence_check_status") == "ok"
            and f.get("independently_verified") is True
        ):
            return {"decision": "verify_evidence"}
        return dict(
            decision="internal_preview",
            finding_id=f["finding_id"],
            evidence=f["evidence_ref"],
            severity=f.get("severity"),
            concept_html=concept(domain),
            value="Explain page relevance to searchers",
            complexity="Single page metadata edit",
        )
    return {"decision": "no_supported_finding"}


def report(state, now):
    if state.get("storage_authority") != "postgres" or not state.get("checkpoint_import"):
        raise ValueError("Unverified authority")
    slot = int(now.timestamp()) // 1800
    queue = state.get("pending_search_review", {})
    known = {
        canonical_domain(p["domain"])
        for key in ("prospects", "discovery_candidates")
        for p in state.get(key, {}).values()
    }
    eligible = sorted(
        k
        for k, v in queue.items()
        if v.get("audit_authorized") is False
        and v.get("status") == "pending_policy_review"
        and k == v.get("domain")
        and canonical_domain(k) == k
        and k not in known
    )
    rows = {k: assess(p) for k, p in state["prospects"].items()}
    return dict(
        slot=slot,
        observed_at=now.isoformat(),
        pending_policy=len(eligible),
        next_policy_review=eligible[slot % len(eligible)] if eligible else None,
        decisions=dict(Counter(r["decision"] for r in rows.values())),
        reviews=rows,
        outbound_enabled=False,
        financials=None,
        delivery=None,
    )


def main():
    from scripts.postgres_store import PostgresPipelineStore

    try:
        if os.environ.get("WA_FREE_REVIEW") != "true":
            raise ValueError("Paused")
        packet = report(PostgresPipelineStore().read(), datetime.now(timezone.utc))
        write_encrypted(
            packet,
            os.environ["MM_REPORT_PUBLIC_KEY_B64"],
            Path(os.environ["RUNNER_TEMP"]) / "agency.enc",
        )
        print(json.dumps({"slot": packet["slot"], "outbound_enabled": False}))
    except Exception:
        raise SystemExit("Private review failed. No contact attempted.") from None


if __name__ == "__main__":
    main()
