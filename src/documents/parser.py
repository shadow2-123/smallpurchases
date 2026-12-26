import logging
import re
from functools import cached_property
from pathlib import Path
from typing import List, Any

from mz_ml import DeliveryExtractor
from office_oxide import Document

from documents.schemas import DocumentParseResult, ParsedDocumentText, Product, Table


log = logging.getLogger(__name__)


class DocumentParser:
    @cached_property
    def _delivery_extractor(self) -> DeliveryExtractor:
        return DeliveryExtractor()

    def parse(self, data: bytes, filename: str) -> DocumentParseResult:
        suffix = Path(filename).suffix.lower()

        if suffix not in {".doc", ".docx"}:
            return DocumentParseResult(
                products_list=[],
                delivery_terms=[],
                delivery_places=[]
            )

        delivery_terms = []
        delivery_places = []

        with Document.from_bytes(data, suffix.lstrip(".")) as document:
            try:
                text = document.plain_text()
                if text.strip():
                    delivery = self._delivery_extractor.extract(text)
                    delivery_terms = self._unique(delivery.times)
                    delivery_places = self._unique(delivery.places)
            except Exception:
                log.exception("Ошибка mz_ml при обработке %s", filename)
                delivery_terms = []
                delivery_places = []

            if not delivery_terms or not delivery_places:
                candidates = self._candidates(self._read(document))
                delivery_terms = delivery_terms or self._find_delivery_terms(candidates)
                delivery_places = delivery_places or self._find_delivery_places(candidates)

        delivery_places = [
            place
            for place in delivery_places
            if place not in delivery_terms
        ]

        return DocumentParseResult(
            products_list=[],
            delivery_terms=delivery_terms,
            delivery_places=delivery_places,
        )

    def _read(self, document: Document) -> ParsedDocumentText:
        ir = document.to_ir()

        paragraphs = []
        tables = []

        for section in ir.get("sections", []):
            for element in self._blocks(section.get("elements", [])):
                element_type = element.get("type")

                if element_type in {"paragraph", "heading"}:
                    text = self._extract_text(element.get("content", []))

                    if text:
                        paragraphs.extend(
                            self._split_paragraph(text)
                        )

                elif element_type == "table":
                    rows = []

                    for row in element.get("rows", []):
                        cells = []

                        for cell in row.get("cells", []):
                            text = self._extract_text(
                                cell.get("content", [])
                            )
                            cells.append(text)

                        rows.append(cells)

                    tables.append(Table(rows=rows))

        return ParsedDocumentText(
            paragraphs=paragraphs,
            tables=tables,
        )

    def _blocks(self, elements):
        for element in elements:
            if element.get("type") == "list":
                yield from self._list_blocks(element)
            elif element.get("type") == "text_box":
                yield from self._blocks(element.get("content", element.get("elements", [])))
            else:
                yield element

    def _list_blocks(self, block):
        for item in block.get("items", []):
            yield from self._blocks(item.get("content", []))
            if item.get("nested"):
                yield from self._list_blocks(item["nested"])

    def _find_products(self, document: ParsedDocumentText) -> List[Product]:
        return []

    def _find_delivery_terms(
            self,
            candidates: List[str],
    ) -> List[str]:
        result = []
        contract_terms = []
        for text in candidates:
            clause = self._clause(text)
            if re.match(r"срок исполнения (?:контракта|договора)\s*[:–-]", clause) and self._has_time_expression(clause):
                contract_terms.append(text)
            if not re.match(
                r"(?:(?:срок[и]?|период) (?:поставки|доставки|передачи|выполнения)"
                r"|(?:поставка|доставка|отгрузка|передача)\b"
                r"|(?:товар\w*|продукци\w*) (?:доставля|поставля)"
                r"|поставщик (?:самостоятельно |обязуется |должен )?"
                r"(?:доставляет|осуществляет поставку|поставить|поставляет))", clause,
            ):
                continue
            if re.match(r"(?:поставка|доставка|передача) (?:документ|накладн)", clause):
                continue
            if self._has_time_expression(clause) or re.search(
                r"(?:по заявк\w*|на основании заявки) [«\"]?заказчика", clause
            ):
                result.append(text)
        return self._unique(result or contract_terms)

    @staticmethod
    def _clause(text):
        return re.sub(r"^(?:\d+\.)+\s*", "", text.casefold()).strip()

    def _extract_text(self, content: list[dict[str, Any]]) -> str:
        # Runs are adjacent pieces of a word; paragraphs are separate blocks.
        parts = []
        for item in self._blocks(content):
            kind = item.get("type")
            if kind == "text":
                parts.append(item.get("text", ""))
            elif kind == "table":
                for row in item.get("rows", []):
                    for cell in row.get("cells", []):
                        parts.extend(["\n", self._extract_text(cell.get("content", [])), "\n"])
            elif kind == "line_break":
                parts.append("\n")
            if "content" in item:
                nested = self._extract_text(item["content"])
                if kind in {"paragraph", "heading"}:
                    parts.extend(["\n", nested, "\n"])
                else:
                    parts.append(nested)
        return "".join(parts)

    def _candidates(self, document: ParsedDocumentText) -> List[str]:
        candidates = list(self._lines(document.paragraphs))
        for table in document.tables:
            address_columns = []
            for row in table.rows:
                cells = [self._normalize_text(cell) for cell in row]
                headers = [i for i, cell in enumerate(cells) if self._place_label(cell)]
                if headers and len(cells) == 2 and headers == [0] and self._address(cells[1]):
                    candidates.append(cells[0].rstrip(":.") + ": " + cells[1])
                elif headers:
                    address_columns = headers
                else:
                    for i in address_columns:
                        if i < len(cells) and self._address(cells[i]):
                            candidates.append("Место поставки: " + cells[i])
                if len(cells) == 2 and re.fullmatch(r"сроки? (?:поставки|доставки)[:.]?", cells[0], re.I):
                    candidates.append(" ".join(cells))
                for cell in row:
                    candidates.extend(self._lines(cell.splitlines()))
        return candidates

    def _lines(self, paragraphs):
        pending = ""
        for paragraph in paragraphs:
            for part in self._split_paragraph(paragraph):
                text = self._normalize_text(part)
                if self._place_label(text):
                    pending = text
                else:
                    if pending and self._address(text) and not re.match(r"\d+\.\d+|\w+\s*:", text):
                        yield pending.rstrip(":.") + ": " + text
                    else:
                        yield text
                    pending = ""

    def _place_label(self, text):
        return re.fullmatch(r"(?:место|адрес) (?:поставки|доставки|получател(?:я|ей))"
                            r"(?: \(доставки\))?[:.]?", self._clause(text))

    @staticmethod
    def _address(text):
        return re.search(r"\b(?:ул\.|улица\b|г\.\s*[а-я]|д\.\s*\d|шоссе\b|площадь\b|"
                         r"проспект\b|переулок\b|с\.\s*[а-я]|п\.\s*[а-я]|\d{6}\b)", text, re.I)

    def _unique(self, texts: List[str]) -> List[str]:
        result = []
        seen = set()
        for text in texts:
            text = self._normalize_text(text)
            key = self._clause(text).replace("ё", "е")
            key = re.sub(r"^(место поставки|срок поставки)\s*[:–-]\s*", r"\1 ", key)
            if key and key not in seen:
                result.append(text)
                seen.add(key)
        return result

    @staticmethod
    def _normalize_text(text: str) -> str:
        return re.sub(r"\s+", " ", text).strip()

    @staticmethod
    def _has_time_expression(text: str) -> bool:
        lower = re.sub(
            r"\bот\s+\d{1,2}[./-]\d{1,2}[./-]\d{2,4}\s*(?:г(?:ода|\.)?\s*)?№\s*[\w-]+",
            "", text.lower(),
        )

        time_keywords = (
            "в течение",
            "в течении",
            "не позднее",
            "однократно до",
            "однократно, до",
            "в период с",
            "календарных дней",
            "рабочих дней",
        )

        if any(keyword in lower for keyword in time_keywords):
            return True

        return bool(re.search(
            r"\b(?:0?[1-9]|[12]\d|3[01])[./-](?:0?[1-9]|1[0-2])[./-](?:\d{4}|\d{2})(?=\b|г\b)"
            r"|\b\d{1,2}\s+(?:января|февраля|марта|апреля|мая|июня|июля|августа|сентября|октября|ноября|декабря)\b"
            r"|\b\d+\s*(?:\([^()]*\)\s*)?(?:(?:рабочих|календарных)\s+)?(?:дней|дня|день|суток|недел[ьи]|месяц(?:а|ев)?)\b"
            r"|\b(?:через|за)\s+\d+\s*(?:\([^)]*\)\s*)?(?:(?:рабочих|календарных)\s+)?(?:дн|день|недел|месяц|час)"
            r"|\bс\s+\d{1,2}[.:]\d{2}\s+до\s+\d{1,2}[.:]\d{2}", lower,
        ))

    def _find_delivery_places(
            self,
            candidates: List[str],
    ) -> List[str]:
        result = []
        for text in candidates:
            clause = self._clause(text)
            if re.search(r"^(?:(?:адрес|место) )?(?:поставк[аи]|доставк[аи]|передач[аи]) (?:оригиналов |копий )?(?:документ|накладн)", clause):
                continue
            labeled = re.match(
                r"(?:(?:место|адрес) (?:поставки|доставки|передачи|получателя)"
                r"|объект\s*:)", clause,
            )
            action = re.match(
                r"(?:поставка|доставка|передача|продукция доставляется|товар поставляется"
                r"|поставщик (?:самостоятельно |обязуется )?(?:доставляет|поставляет|осуществляет)"
                r"|продавец передает)", clause,
            )
            if action and "самовывоз" in clause and "азс" in clause:
                result.append(text)
            elif (labeled or action) and self._address(text):
                if clause.startswith("объект:"):
                    text = re.split(r"(?<=\.)\s+(?=[А-ЯЁ][а-яё]{2,}\s)", text, maxsplit=1)[0]
                result.append(text)
            elif labeled and ":" in clause:
                value = clause.partition(":")[2].strip()
                if re.match(r"(?:склад|территория|пункт выдачи|азс|магазин|самовывоз|мбоу|буз|мбдоу|гбуз)\b", value):
                    result.append(text)
        return self._unique(result)

    @staticmethod
    def _split_paragraph(text: str) -> List[str]:
        parts = []
        start = 0
        pattern = r"(?<!\d)(?<!\d\.)\d{1,3}(?:\.\d{1,3})+\.\s*(?=[А-ЯЁA-Z])"
        for match in re.finditer(pattern, text):
            prefix = text[:match.start()]
            if re.search(r"(?:\bп\.|\bпп\.|\bпункт[а-я]*|\bподпункт[а-я]*)\s*$", prefix, re.I):
                continue
            if match.start() > start:
                parts.append(text[start:match.start()].strip())
            start = match.start()
        parts.append(text[start:].strip())
        return [part for part in parts if part]