import re

from .schemas import Product, Table


class SpecificationParser:
    NAME_HEADERS = (
        "наименование",
        "наименованиетовара",
        "наименованиематериала",
        "товарыработыуслуги",
        "наименованиехарактеристикитовара",
        "наименованиетоваратехническиехарактеристики",
    )

    QUANTITY_HEADERS = (
        "количество",
        "колво",
        "колва",
    )

    UNIT_HEADERS = (
        "изм",
        "едизм",
        "едиз",
        "едизмтовара",
        "единицаизмерения",
        "единицыизмерения",
    )

    QUANTITY_PATTERN = re.compile(
        r"^\d+(?:\s\d{3})*(?:[.,]\d+)?"
        r"(?:\s*(?:шт|штук|штука|штуки|"
        r"компл|комплект|ед|м|кг|упак|пар)\.?)?$",
        re.IGNORECASE,
    )

    def parse(self, tables: list[Table]) -> list[Product]:
        products = []

        for table in tables:
            products.extend(self._parse_table(table))

        return products

    def _parse_table(self, table: Table) -> list[Product]:
        products = []
        columns = None
        header_width = 0

        for row in table.rows:
            cells = [
                self._clean_text(cell)
                for cell in row
            ]

            if not any(cells):
                continue

            header = self._find_header(cells)

            if header is not None:
                columns = header
                header_width = len(cells)
                continue

            if columns is None:
                continue

            if len(cells) != header_width:
                continue

            if self._is_service_row(cells):
                continue

            name = cells[columns["name"]]

            if not self._is_product_name(name):
                continue

            quantity = None
            unit = None

            if columns["quantity"] is not None:
                value = cells[columns["quantity"]]

                if value == name:
                    continue

                if self.QUANTITY_PATTERN.fullmatch(value):
                    quantity = value

            if columns["unit"] is not None:
                unit = cells[columns["unit"]] or None

            products.append(
                Product(
                    name=name,
                    quantity=quantity,
                    unit=unit,
                )
            )

        return products

    def _find_header(
        self,
        cells: list[str],
    ) -> dict[str, int | None] | None:

        normalized = [
            self._normalize_header(cell)
            for cell in cells
        ]

        names = []
        quantities = []
        units = []

        for index, value in enumerate(normalized):
            if self._is_name_header(value):
                names.append(index)

            elif value.startswith(self.QUANTITY_HEADERS):
                if "характеристик" not in value:
                    quantities.append(index)

            elif value in self.UNIT_HEADERS:
                units.append(index)

        if len(names) != 1:
            return None

        if len(quantities) > 1:
            return None

        if not quantities:
            if normalized[names[0]] == "наименование":
                return None

        return {
            "name": names[0],
            "quantity": quantities[0] if quantities else None,
            "unit": units[0] if len(units) == 1 else None,
        }

    def _is_name_header(self, value: str) -> bool:
        if value in self.NAME_HEADERS:
            return True

        if value.startswith("наименованиетовара"):
            if "соответствии" in value:
                return False

            return True

        return value.startswith("товарнаименование")

    @staticmethod
    def _normalize_header(value: str) -> str:
        return re.sub(
            r"[\W_]+",
            "",
            value.lower(),
        )

    @staticmethod
    def _clean_text(value: str) -> str:
        return " ".join((value or "").split())

    @staticmethod
    def _is_service_row(cells: list[str]) -> bool:
        values = [cell for cell in cells if cell]

        if not values:
            return True

        if len(values) > 1 and len(set(values)) == 1:
            return True

        if all(
            re.fullmatch(r"\d+\.?", value)
            for value in values
        ):
            return True

        return any(
            re.match(
                r"^(итого|всего|итоговая стоимость)\b",
                value,
                re.IGNORECASE,
            )
            for value in values
        )

    @staticmethod
    def _is_product_name(value: str) -> bool:
        if not value:
            return False

        if not re.search(r"[а-яёa-z]", value, re.IGNORECASE):
            return False

        if value.lower().startswith("наименование"):
            return False

        return True