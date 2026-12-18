#!/usr/bin/env python3
"""Interactive Calculator — Live estimate & quote generator.

Usage:
    python3 calculator.py                          # Interactive mode
    python3 calculator.py --url example.com        # Quick estimate
    python3 calculator.py --web                    # Generate web calculator
"""
import argparse, json, re, sys
from datetime import datetime
from pathlib import Path

# Import from quote_engine
from quote_engine import estimate_cost, calculate_roi, generate_quote_html, INDUSTRY_AVG, RATES

def interactive():
    """Interactive CLI calculator."""
    print("\n" + "="*60)
    print("  🧮 Website Rescue Calculator — CATALYX Labs")
    print("="*60)
    print()
    
    # Get URL
    url = input("🌐 Website URL (or domain): ").strip()
    if not url:
        print("❌ URL required")
        return
    
    # Clean domain
    domain = re.sub(r'^https?://', '', url).split('/')[0]
    
    # Check for existing audit
    audit_path = Path(f"audits/{domain}.json")
    alt_path = Path(f"audits/www.{domain}.json")
    
    if audit_path.exists():
        data = json.loads(audit_path.read_text())
        print(f"\n✅ Found existing audit: {data.get('defect_count')} defects, score {data.get('score')}/100")
    elif alt_path.exists():
        data = json.loads(alt_path.read_text())
        print(f"\n✅ Found existing audit: {data.get('defect_count')} defects, score {data.get('score')}/100")
    else:
        print(f"\n⚠ No audit found for {domain}")
        print("  Run: python3 ultimate_auditor.py", domain)
        score = input("\n  Enter health score (0-100, lower=worse): ").strip()
        score = int(score) if score.isdigit() else 50
        data = {
            "domain": domain,
            "score": score,
            "defect_count": 0,
            "defects": [],
            "evidence": {},
            "meta": {},
        }
    
    # Revenue inputs
    print("\n💰 Revenue Information (press Enter for defaults)")
    monthly_revenue = input(f"  Monthly website revenue [${INDUSTRY_AVG['annual_revenue_estimate']/12:,.0f}]: ").strip()
    monthly_revenue = float(monthly_revenue) if monthly_revenue else INDUSTRY_AVG['annual_revenue_estimate']/12
    
    monthly_visitors = input(f"  Monthly visitors [{INDUSTRY_AVG['monthly_visitors']}]: ").strip()
    monthly_visitors = int(monthly_visitors) if monthly_visitors else INDUSTRY_AVG['monthly_visitors']
    
    conversion_rate = input(f"  Current conversion rate [{INDUSTRY_AVG['conversion_rate']*100}%]: ").strip()
    conversion_rate = float(conversion_rate)/100 if conversion_rate else INDUSTRY_AVG['conversion_rate']
    
    # Calculate
    defects = data.get("defects", [])
    roi = calculate_roi(data, monthly_revenue, monthly_visitors)
    
    total_min = sum(estimate_cost(d.get("defect", ""))["min"] for d in defects)
    total_max = sum(estimate_cost(d.get("defect", ""))["max"] for d in defects)
    total_estimate = sum(estimate_cost(d.get("defect", ""))["estimate"] for d in defects)
    
    # Display results
    print("\n" + "="*60)
    print("  📊 ESTIMATE SUMMARY")
    print("="*60)
    print(f"\n  Domain: {domain}")
    print(f"  Health Score: {data.get('score', 0)}/100")
    print(f"  Defects Found: {len(defects)}")
    print(f"\n  💵 FIX COST:")
    print(f"     Minimum:  ${total_min:,.0f}")
    print(f"     Estimate: ${total_estimate:,.0f}")
    print(f"     Maximum:  ${total_max:,.0f}")
    print(f"\n  📈 ROI PROJECTION (12 months):")
    print(f"     Revenue Gain: ${roi['annual_revenue_gain']:,.0f}/year")
    print(f"     Monthly Gain: ${roi['monthly_revenue_gain']:,.0f}/month")
    print(f"     Improvement:  {roi['improvement_pct']}%")
    print(f"     ROI Multiple: {roi['roi_multiple']}x")
    
    payback_months = total_estimate / roi['monthly_revenue_gain'] if roi['monthly_revenue_gain'] > 0 else float('inf')
    if payback_months < 100:
        print(f"     Payback:      {payback_months:.1f} months")
    
    print(f"\n  Conversion: {roi['current_conversion_rate']}% → {roi['projected_conversion_rate']}%")
    print(f"  Additional visitors/month: +{roi['additional_monthly_visitors']}")
    
    # Priority ranking
    if defects:
        print(f"\n  🔧 TOP PRIORITIES:")
        # Sort by cost-impact ratio (hours saved vs impact)
        sorted_defects = sorted(defects, key=lambda d: estimate_cost(d.get("defect", ""))["estimate"])
        for i, d in enumerate(sorted_defects[:5], 1):
            cost = estimate_cost(d.get("defect", ""))
            print(f"     {i}. {d['defect']} — ${cost['estimate']:,.0f}")
    
    print("\n" + "="*60)
    
    # Generate quote?
    gen = input("\n  Generate HTML quote? [Y/n]: ").strip().lower()
    if gen != 'n':
        output_path = f"outputs/quote_{domain}.html"
        html = generate_quote_html(data, monthly_revenue, monthly_visitors)
        Path(output_path).parent.mkdir(parents=True, exist_ok=True)
        Path(output_path).write_text(html)
        print(f"\n  ✅ Quote saved: {output_path}")
    
    # Generate all defects quote?
    if len(defects) > 0:
        full = input("  Generate full quote (all defects)? [Y/n]: ").strip().lower()
        if full != 'n':
            data_full = {**data, "defects": defects}
            output_path = f"outputs/quote_{domain}_full.html"
            html = generate_quote_html(data_full, monthly_revenue, monthly_visitors)
            Path(output_path).write_text(html)
            print(f"  ✅ Full quote saved: {output_path}")


def quick_estimate(url: str):
    """Quick estimate from URL."""
    domain = re.sub(r'^https?://', '', url).split('/')[0]
    
    # Try to find audit
    for p in [f"audits/{domain}.json", f"audits/www.{domain}.json"]:
        if Path(p).exists():
            data = json.loads(Path(p).read_text())
            roi = calculate_roi(data)
            total = sum(estimate_cost(d.get("defect", ""))["estimate"] for d in data.get("defects", []))
            print(f"\n{domain}: {data.get('score')}/100, {data.get('defect_count')} defects")
            print(f"Estimate: ${total:,.0f} | ROI: {roi['roi_multiple']}x | Gain: ${roi['annual_revenue_gain']:,.0f}/yr")
            return
    
    print(f"No audit found for {domain}. Run: python3 ultimate_auditor.py {domain}")


def generate_web_calculator():
    """Generate interactive web calculator."""
    from auditor_toolkit.web_components import save_web_calculator
    save_web_calculator()
    print("✅ Web calculator saved: outputs/calculator.html")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description="Website Rescue Calculator")
    p.add_argument("--url", help="Quick estimate from URL")
    p.add_argument("--web", action="store_true", help="Generate web calculator")
    args = p.parse_args()
    
    if args.url:
        quick_estimate(args.url)
    elif args.web:
        generate_web_calculator()
    else:
        interactive()
