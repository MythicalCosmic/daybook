"""The owner's stock lists read a fixed number of queries however many rows they show: the
person on each row (`by`, `received_by`, `started_by`) and each line's batch come with it."""

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from apps.inventory import services
from apps.inventory.models import MissingRequest
from apps.inventory.tests.conftest import D, line, receive
from apps.inventory.tests.factories import ProductFactory

pytestmark = pytest.mark.django_db


def base(company) -> str:
    return f"/api/v1/owner/companies/{company.pk}/stock"


def queries_of(client, url: str) -> int:
    with CaptureQueriesContext(connection) as ctx:
        response = client.get(url)
    assert response.status_code == 200, response.content
    return len(ctx.captured_queries)


def stock_up(shop, by, branch, supplier, how_many: int, tag: str):
    for index in range(how_many):
        product = ProductFactory(company=shop, name=f"Ibuprofen 200 mg №{index}{tag}")
        receive(
            shop, by, branch, supplier, [line(product, f"{tag}{index}")], invoice=f"{tag}-{index}"
        )


def test_movements_and_receipts_read_as_much_with_more_rows(
    shop, owner, head, chilonzor, supplier, owner_api
):
    client = owner_api(owner)
    urls = [f"{base(shop)}/movements/", f"{base(shop)}/receipts/"]
    stock_up(shop, owner, chilonzor, supplier, 2, "A")
    few = {url: queries_of(client, url) for url in urls}

    stock_up(shop, head, chilonzor, supplier, 6, "B")

    assert {url: queries_of(client, url) for url in urls} == few


def test_a_reviewed_count_reads_as_much_with_more_lines(
    shop, owner, chilonzor, yunusobod, supplier, owner_api
):
    stock_up(shop, owner, chilonzor, supplier, 2, "C")
    stock_up(shop, owner, yunusobod, supplier, 6, "Y")
    reviewed = []
    for branch in (chilonzor, yunusobod):
        count = services.start_count(branch, by=owner)
        services.record_counted(
            count, by=owner, counted={row.pk: D(1) for row in count.lines.all()}
        )
        reviewed.append(services.submit_count(count, by=owner))
    small, big = reviewed
    assert (small.lines.count(), big.lines.count()) == (2, 6)
    client = owner_api(owner)

    detail = client.get(f"{base(shop)}/counts/{big.pk}/").json()
    assert all("value_difference" in row for row in detail["lines"])  # costs shown, not blind
    assert queries_of(client, f"{base(shop)}/counts/{small.pk}/") == queries_of(
        client, f"{base(shop)}/counts/{big.pk}/"
    )
    assert queries_of(client, f"{base(shop)}/counts/") <= 6


def test_the_defektura_reads_as_much_with_more_requests(
    shop, owner, head, ali, chilonzor, owner_api
):
    def ask(by, name: str) -> None:
        MissingRequest.objects.create(company=shop, branch=chilonzor, name=name, requested_by=by)

    client = owner_api(owner)
    url = f"{base(shop)}/defektura/"
    ask(ali, "Sitramon")
    few = queries_of(client, url)
    for index, person in enumerate((owner, head, ali, head)):
        ask(person, f"Validol {index}")

    assert queries_of(client, url) == few
    assert len(client.get(url).json()) == 5
