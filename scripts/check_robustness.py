"""运行原创网页变体矩阵，保存关键解析成功与错误拒绝结果。"""
import argparse
import asyncio
import itertools
import json
from pathlib import Path
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'backend'))
sys.path.insert(0, str(ROOT))
from app.analyzer.site import analyze_site
from app.core.config import Settings
from app.rule_engine.builder import build_book_source
from app.validator.rules_validator import RuleValidator
from fixtures.robustness import ROOT as SITE, LAYOUTS, FAULTS, TITLES, MatrixFetcher, pages_for


async def run_case(layout, fault, title_mode):
    fetcher = MatrixFetcher(pages_for(layout, fault, title_mode))
    result = dict(layout=layout, fault=fault, title_mode=title_mode, passed=False, expected_readable=fault != 'all_missing')
    try:
        bundle = await analyze_site(SITE + '/', fetcher, Settings(max_sample_pages=16), enable_explore=False, test_keyword='海港')
        source = build_book_source(bundle, Settings()).book_source
        report = RuleValidator(bundle).validate(source)
        verified = build_book_source(bundle, Settings(), report=report).verified
        correct_sample = not (fault == 'wrong_first_title' and bundle.content_page and bundle.content_page.url.endswith('/101.html'))
        result.update(passed=(verified == result['expected_readable']) and correct_sample,
            verified=verified, requests=fetcher.request_count,
            content_url=bundle.content_page.url if bundle.content_page else '',
            failed_checks=[c.name for c in report.checks if c.status == 'failed'])
    except Exception as exc:
        result['error'] = str(exc)
        result['passed'] = False
    return result


async def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--output', default='data/robustness-report.json')
    args = parser.parse_args()
    started = time.monotonic()
    cases = [await run_case(*case) for case in itertools.product(LAYOUTS, FAULTS, TITLES)]
    summary = dict(total=len(cases), passed=sum(c['passed'] for c in cases),
        readable_passed=sum(c['passed'] and c['expected_readable'] for c in cases),
        negative_passed=sum(c['passed'] and not c['expected_readable'] for c in cases),
        elapsed_seconds=round(time.monotonic()-started, 2), cases=cases)
    output = ROOT / args.output
    output.parent.mkdir(parents=True,exist_ok=True)
    output.write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps({k:v for k,v in summary.items() if k!='cases'},ensure_ascii=False),flush=True)
    if summary['passed'] != summary['total']:
        sys.exit(1)


if __name__ == '__main__':
    asyncio.run(main())
