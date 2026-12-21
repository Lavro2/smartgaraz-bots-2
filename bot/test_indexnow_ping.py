import indexnow_ping as ip


class _R:
    def __init__(self, code):
        self.status_code = code


class _S:
    def __init__(self, code=200, boom=False):
        self.calls = []
        self.code = code
        self.boom = boom

    def post(self, url, json=None, timeout=None):
        if self.boom:
            raise RuntimeError("down")
        self.calls.append(json)
        return _R(self.code)


def test_url_filter():
    assert ip.url_from_wc_row({"status": "publish", "permalink": "https://www.smartgaraz.sk/produkt/a/"})
    assert ip.url_from_wc_row({"status": "draft", "permalink": "https://www.smartgaraz.sk/produkt/a/"}) is None
    assert ip.url_from_wc_row({"status": "publish", "permalink": "https://www.smartgaraz.sk/?p=5"}) is None
    assert ip.url_from_wc_row({"status": "publish", "catalog_visibility": "hidden", "permalink": "https://www.smartgaraz.sk/produkt/a/"}) is None


def test_dry_run_sends_nothing():
    s = _S()
    assert ip.submit(["https://www.smartgaraz.sk/produkt/a/"], dry_run=True, session=s) == 0
    assert s.calls == []


def test_submit_and_errors_never_raise():
    s = _S()
    assert ip.submit(["https://www.smartgaraz.sk/produkt/a/"] * 2, session=s) == 1
    assert s.calls[0]["key"] == ip.INDEXNOW_KEY
    assert ip.submit(["https://www.smartgaraz.sk/produkt/a/"], session=_S(boom=True)) == 0
    assert ip.submit(["https://www.smartgaraz.sk/produkt/a/"], session=_S(code=500)) == 0
