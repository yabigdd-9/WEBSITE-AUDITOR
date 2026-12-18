"""
Phase 2: Post-approval automation for qualified Canterbury businesses.
Only runs after human approval per prospect.
All operations are deterministic, zero paid calls, zero external sends by default.
"""
import json
import sys
from pathlib import Path
from datetime import datetime, timezone

import mm_core as core
import mm_approval as appr
import mm_email_store as email_store
import mm_email as email_engine
import mm_email as email_finder


def get_approved_businesses(d):
    """Get businesses with APPROVED approval records."""
    rows = d.execute("""
        SELECT b.id, b.name, b.public_website, b.region, ar.id as approval_id
        FROM businesses b
        JOIN approval_records ar ON ar.business_id = b.id
        WHERE ar.status = 'APPROVED'
        AND b.is_dummy = 0
    """).fetchall()
    return [dict(r) for r in rows]


def run_email_finder_for_business(d, bid, name, website, campaign="default"):
    """Run Email Finder V2 for a business after approval.
    Only first-party observed emails from public pages.
    """
    print(f"  Running Email Finder V2 for {name} (bid={bid})...")
    
    # Create a case file for the email finder
    case_dir = Path(core.root()) / "reports" / "email_finder" / f"business-{bid}"
    case_dir.mkdir(parents=True, exist_ok=True)
    
    # Fetch website contact page
    try:
        import urllib.request
        req = urllib.request.Request(website, headers={"User-Agent": email_engine.UA})
        response = urllib.request.urlopen(req, timeout=15)
        html = response.read().decode('utf-8', errors='ignore')
    except Exception as e:
        print(f"    Could not fetch {website}: {e}")
        return []
    
    # Extract emails from visible text (first-party observation)
    emails = email_engine.extract_emails_from_html(html)
    
    results = []
    for addr in emails:
        normalized = email_engine.normalize_email(addr)
        if not normalized:
            continue
        
        # Run verification pipeline
        verification = email_finder.verify_email(d, bid, normalized, website)
        results.append(verification)
    
    return results


def create_message_draft(d, bid, name, website, quote_band, recipient_email):
    """Create message draft in mm_messages after approval."""
    # Load the review packet draft
    packet_dir = Path(core.root()) / "reports" / "packets" / f"business-{bid}"
    draft_path = packet_dir / "draft-message.txt"
    
    if not draft_path.exists():
        raise ValueError(f"No draft found at {draft_path}")
    
    draft_body = draft_path.read_text()
    
    # Create message record
    msg_id = core.create_message(
        d, bid, recipient_email, draft_body,
        kind='initial', campaign='canterbury_pilot'
    )
    
    print(f"    Created message draft (id={msg_id}) for {recipient_email}")
    return msg_id


def record_consent(d, bid, email, basis, verified_by, method="first_party_observed"):
    """Record consent for a contact (required for outreach)."""
    core.record_contact_evidence(
        d, bid, email, basis, verified_by, method
    )
    print(f"    Recorded consent for {email} (basis: {basis})")


def confirm_quote_scope(d, bid, hours_confirmed, access_confirmed, delivery_confirmed):
    """Confirm quote scope with business before issuing."""
    # This would be done via human interaction
    # For automation, we record the confirmation
    d.execute("""
        UPDATE mm_proposals 
        SET scope_confirmed=1, hours_confirmed=?, access_confirmed=?, delivery_confirmed=?, confirmed_at=?
        WHERE business_id=?
    """, (hours_confirmed, access_confirmed, delivery_confirmed, core.now(), bid))
    print(f"    Quote scope confirmed for bid={bid}")


def run_phase2_for_approved(d):
    """Main Phase 2 entry point."""
    approved = get_approved_businesses(d)
    
    if not approved:
        print("No approved businesses found. Run ./mm approval-decide first.")
        return
    
    print(f"Found {len(approved)} approved businesses:")
    for biz in approved:
        print(f"  - Business {biz['id']}: {biz['name']} ({biz['public_website']})")
    
    for biz in approved:
        bid = biz['id']
        name = biz['name']
        website = biz['public_website']
        
        print(f"\nProcessing {name} (bid={bid})...")
        
        # 1. Run Email Finder V2
        verifications = run_email_finder_for_business(d, bid, name, website)
        
        # 2. For each VERIFIED_HIGH email, record consent and create draft
        for v in verifications:
            if v.get('confidence_label') == 'VERIFIED_HIGH':
                email_addr = v['email']
                
                # Record consent (human must provide basis)
                # For now, skip - requires human input
                print(f"    VERIFIED_HIGH email found: {email_addr}")
                print(f"    Run: ./mm email-status {bid} to review")
                
                # Create message draft if we have a quote band
                # (Would need quote scope confirmation first)
                print(f"    Run: ./mm quote {bid} --recipient {email_addr} --body-file <path> --price-nzd <cents>")
        
        print(f"  Done with {name}")
    
    print("\nPhase 2 setup complete. Manual steps required:")
    print("  1. Record consent: ./mm email-status <bid>")
    print("  2. Confirm quote scope")
    print("  3. Create message draft: ./mm draft <bid> --recipient <email> --body-file <path>")
    print("  4. Request approval: ./mm approval-check <bid>")


if __name__ == "__main__":
    with core.connect() as d:
        run_phase2_for_approved(d)
