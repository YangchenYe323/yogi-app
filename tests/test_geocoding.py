from yogi_worker.geocoding import NominatimReverseResponse, compose_place_label


def test_short_place_label_prefers_locality_and_region() -> None:
    payload: NominatimReverseResponse = {
        "display_name": "Kawaguchi, Fujikawaguchiko, Minamitsuru County, Yamanashi, Japan",
        "address": {
            "quarter": "Kawaguchi",
            "town": "Fujikawaguchiko",
            "county": "Minamitsuru County",
            "province": "Yamanashi Prefecture",
            "country": "Japan",
        },
    }
    assert compose_place_label(payload) == "Fujikawaguchiko, Yamanashi Prefecture"


def test_place_label_falls_back_to_display_name() -> None:
    assert compose_place_label({"address": {}, "display_name": "Somewhere"}) == "Somewhere"
    assert compose_place_label({}) is None
