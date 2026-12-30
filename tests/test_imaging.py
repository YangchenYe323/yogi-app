from yogi_worker.imaging import variant_widths


def test_full_size_ladder() -> None:
    assert variant_widths(6240) == [480, 960, 1600, 2400]


def test_small_master_keeps_original_width() -> None:
    assert variant_widths(500) == [480, 500]
    assert variant_widths(200) == [200]
