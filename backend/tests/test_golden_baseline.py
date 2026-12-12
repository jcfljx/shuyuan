"""P0 Golden Corpus 门禁与基线对比测试（全离线，零联网）。"""

from __future__ import annotations

import pytest

from fixtures.golden_corpus.scorer import BASELINE_PATH, load_baseline, run_all


@pytest.mark.asyncio
async def test_golden_corpus_gate_and_baseline():
    baseline = load_baseline(BASELINE_PATH)
    assert baseline is not None, "请先运行 python -m fixtures.golden_corpus.scorer --update-baseline 生成基线"

    report = await run_all(previous_baseline=baseline)

    # 1. 门禁站型必须 100% 通过（含 2 个负向对照）
    failed_gates = [
        (s.site_id, s.failure_codes) for s in report.sites if s.expected_verified and not s.passed
    ]
    assert report.gate_pass_rate == 1.0, f"门禁站型失败：{failed_gates}"

    # 2. 绝不允许回归
    assert report.regression_count == 0, "检测到已通过站型退步"

    # 3. 已知失败数量不允许增加
    assert report.known_fail_count <= int(baseline["known_fail_count"]), (
        f"已知失败站型数增加：{report.known_fail_count} > {baseline['known_fail_count']}"
    )

    # 4. 负向对照与脏首页/标签云门禁关键断言
    by_id = {s.site_id: s for s in report.sites}
    assert by_id["same_author_cross_book"].field_accuracy["author"] is True
    assert by_id["repeated_dialogue_content"].field_accuracy["content_contains"] is True
    dirty = by_id["dirty_home_h3_tagcloud_login_search"]
    assert dirty.passed is True
    assert dirty.field_accuracy["name"] is True
    assert dirty.field_accuracy["content_contains"] is True
    assert ">" not in str(dirty.extracted.get("name", ""))
