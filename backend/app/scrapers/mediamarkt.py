import re
from decimal import Decimal
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from app.scrapers.base import ScrapedItem, Scraper, parse_price

# MediaMarkt escribe los miles sin punto («1219,00€»); sin el lookbehind se leería «219,00»
_AMOUNT_RE = re.compile(r"(?<![\d.])(?:\d{1,3}(?:\.\d{3})+|\d+),\d{2}\s*€")
_ID_RE = re.compile(r"-(\d+)\.html")
_PAGE_COUNT_RE = re.compile(r'"pageCount":(\d+)')


class MediaMarktScraper(Scraper):
    """Lee las tarjetas de producto del listado: título, precio actual y precio tachado."""

    key = "mediamarkt"
    base = "https://www.mediamarkt.es"

    def search(self, query: str) -> list[ScrapedItem]:
        # Entre comillas: una marca exacta sin comillas redirige a su landing (/es/brand/x),
        # que no tiene listado. Así se obtienen productos de todas las categorías.
        # El filtro de marca descarta fundas y accesorios "compatibles con" (Apple pasa de
        # ~35.000 resultados a ~4.000); si la tienda no reconoce la marca, se busca sin él.
        items = self._search_pages({"query": f'"{query}"', "brand": query.upper()})
        return items or self._search_pages({"query": f'"{query}"'})

    def _search_pages(self, base_params: dict[str, str]) -> list[ScrapedItem]:
        items: list[ScrapedItem] = []
        seen: set[str] = set()
        page_count = self.settings.max_pages
        for page in range(1, self.settings.max_pages + 1):
            params: dict[str, str | int] = dict(base_params)
            if page > 1:
                params["page"] = page
            html = self.fetch(f"{self.base}/es/search.html", params=params)
            if page == 1 and (m := _PAGE_COUNT_RE.search(html)):
                page_count = min(int(m.group(1)), self.settings.max_pages)
            batch = [i for i in self.parse(html) if i.external_id not in seen]
            if not batch:
                break
            seen.update(i.external_id for i in batch)
            items.extend(batch)
            if page >= page_count:
                break
        return items

    @classmethod
    def parse(cls, html: str) -> list[ScrapedItem]:
        soup = BeautifulSoup(html, "html.parser")
        items: list[ScrapedItem] = []
        seen: set[str] = set()
        for card in soup.select(_CARD_SELECTOR):
            link = card.select_one('a[href*="/product/"]')
            if not link:
                continue
            url = urljoin(cls.base, link["href"])
            heading = card.select_one('[data-test="product-list-item-link"]') or card.select_one(
                "h2, h3"
            )
            title = (heading or link).get_text(" ", strip=True)
            box = card.select_one('[data-test="cofr-price mms-price"]') or card
            # El tachado va en su propio bloque; se saca antes de leer el precio actual para
            # no confundirlo con él (ni con importes sueltos como «Reacondicionado desde…»).
            original = None
            if strike := box.select_one('[data-test^="mms-strike-price-type"]'):
                original = _first_amount(strike)
                strike.decompose()
            price = _first_amount(box)
            if not (title and price) or url in seen:
                continue
            seen.add(url)
            m = _ID_RE.search(url)
            img = card.select_one("img[src]")
            items.append(
                ScrapedItem(
                    external_id=m.group(1) if m else url,
                    title=title,
                    url=url,
                    price=price,
                    original_price=original if original and original > price else None,
                    image_url=img["src"] if img else None,
                )
            )
        return items


# La tarjeta pasó de mms-product-card a mms-cofr-product-card (y el JSON-LD desapareció)
_CARD_SELECTOR = '[data-test="mms-cofr-product-card"], [data-test="mms-product-card"]'


def _first_amount(node) -> Decimal | None:
    m = _AMOUNT_RE.search(node.get_text(" "))
    return parse_price(m.group(0)) if m else None
