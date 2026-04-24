from rulebook_crawler.parser import discover_total_pages

def test_discover_total_pages():
    html = "<html><body>1 / 394 pages</body></html>"
    assert discover_total_pages(html) == 394
