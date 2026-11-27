"""Curated seed of documented events (System 07).

Rules for this file
-------------------
* Only events with a public primary source are listed. Each entry names the source.
* ``verification = "curated"`` means: entered by maintainers from the named source,
  not machine-verified at runtime. Users can mark events ``verified`` after checking.
* Times: FOMC statements are released at 14:00 America/New_York (converted to UTC with
  the correct daylight-saving offset). Other events use day precision unless the time
  is part of the source record.
* ``known_at``: when the event became knowable. Scheduled events (FOMC meetings,
  network upgrades, halvings) are knowable in advance; unscheduled events only when
  they happen. This drives point-in-time visibility in the Time Machine.
"""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, Any
from zoneinfo import ZoneInfo

from sqlalchemy import select

from nexus.core.timeutil import DAY_MS, to_ms
from nexus.db.models import Event

if TYPE_CHECKING:
    from nexus.services import Services

NY = ZoneInfo("America/New_York")
FOMC_CALENDAR = "https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm"

# Scheduled FOMC policy statement dates (Federal Reserve meeting calendars).
FOMC_DATES = (
    "2022-01-26",
    "2022-03-16",
    "2022-05-04",
    "2022-06-15",
    "2022-07-27",
    "2022-09-21",
    "2022-11-02",
    "2022-12-14",
    "2023-02-01",
    "2023-03-22",
    "2023-05-03",
    "2023-06-14",
    "2023-07-26",
    "2023-09-20",
    "2023-11-01",
    "2023-12-13",
    "2024-01-31",
    "2024-03-20",
    "2024-05-01",
    "2024-06-12",
    "2024-07-31",
    "2024-09-18",
    "2024-11-07",
    "2024-12-18",
    "2025-01-29",
    "2025-03-19",
    "2025-05-07",
    "2025-06-18",
    "2025-07-30",
    "2025-09-17",
    "2025-10-29",
    "2025-12-10",
)


def _fomc(date: str) -> dict[str, Any]:
    y, m, d = (int(x) for x in date.split("-"))
    ts = int(datetime(y, m, d, 14, 0, tzinfo=NY).timestamp() * 1000)
    return {
        "slug": f"fomc-{date}",
        "title": f"FOMC policy statement ({date})",
        "category": "monetary_policy",
        "description": "Scheduled Federal Open Market Committee statement release (14:00 New York time).",
        "occurs_at": ts,
        "known_at": ts - 180 * DAY_MS,
        "precision": "minute",
        "scheduled": True,
        "assets": ["*"],
        "source_name": "Board of Governors of the Federal Reserve System — FOMC meeting calendars",
        "source_url": FOMC_CALENDAR,
        "tags": ["macro", "fomc", "scheduled"],
    }


def _day(
    slug: str,
    date: str,
    title: str,
    category: str,
    description: str,
    source: str,
    *,
    scheduled: bool = False,
    lead_days: int = 0,
    assets: list[str] | None = None,
    url: str | None = None,
    tags: list[str] | None = None,
) -> dict[str, Any]:
    ts = to_ms(date)
    return {
        "slug": slug,
        "title": title,
        "category": category,
        "description": description,
        "occurs_at": ts,
        "known_at": ts - lead_days * DAY_MS if scheduled else ts,
        "precision": "day",
        "scheduled": scheduled,
        "assets": assets or ["*"],
        "source_name": source,
        "source_url": url,
        "tags": tags or [],
    }


DOCUMENTED: tuple[dict[str, Any], ...] = (
    _day(
        "btc-halving-2",
        "2016-07-09",
        "Bitcoin block-subsidy halving (block 420,000)",
        "protocol",
        "Block reward fell from 25 to 12.5 BTC at block height 420,000.",
        "Bitcoin blockchain — block 420,000",
        scheduled=True,
        lead_days=90,
        assets=["BTC"],
        tags=["halving"],
    ),
    _day(
        "btc-halving-3",
        "2020-05-11",
        "Bitcoin block-subsidy halving (block 630,000)",
        "protocol",
        "Block reward fell from 12.5 to 6.25 BTC at block height 630,000.",
        "Bitcoin blockchain — block 630,000",
        scheduled=True,
        lead_days=90,
        assets=["BTC"],
        tags=["halving"],
    ),
    _day(
        "btc-halving-4",
        "2024-04-20",
        "Bitcoin block-subsidy halving (block 840,000)",
        "protocol",
        "Block reward fell from 6.25 to 3.125 BTC at block height 840,000.",
        "Bitcoin blockchain — block 840,000",
        scheduled=True,
        lead_days=90,
        assets=["BTC"],
        tags=["halving"],
    ),
    _day(
        "fed-emergency-cut-2020-03-03",
        "2020-03-03",
        "Federal Reserve emergency 50 bp rate cut",
        "monetary_policy",
        "Unscheduled cut of the federal funds target range by 0.5 percentage points.",
        "Federal Reserve press release, 3 March 2020",
        tags=["macro", "unscheduled"],
    ),
    _day(
        "fed-emergency-cut-2020-03-15",
        "2020-03-15",
        "Federal Reserve cuts rates to 0–0.25 %",
        "monetary_policy",
        "Unscheduled Sunday cut of the federal funds target range to 0–0.25 %.",
        "Federal Reserve press release, 15 March 2020",
        tags=["macro", "unscheduled", "covid"],
    ),
    _day(
        "terra-ust-depeg",
        "2022-05-09",
        "TerraUSD (UST) loses its dollar peg",
        "crypto_failure",
        "The algorithmic stablecoin UST fell below $1; LUNA collapsed over the following days.",
        "Terraform Labs public statements; widely reported, May 2022",
        assets=["LUNA", "*"],
        tags=["stablecoin"],
    ),
    _day(
        "eth-merge",
        "2022-09-15",
        "Ethereum 'The Merge' (proof-of-stake transition)",
        "protocol",
        "Ethereum mainnet switched from proof-of-work to proof-of-stake.",
        "ethereum.org — The Merge",
        scheduled=True,
        lead_days=21,
        assets=["ETH"],
        url="https://ethereum.org/en/roadmap/merge/",
        tags=["upgrade"],
    ),
    _day(
        "ftx-chapter-11",
        "2022-11-11",
        "FTX files for Chapter 11 bankruptcy",
        "crypto_failure",
        "FTX Trading Ltd. and affiliates filed for Chapter 11 protection.",
        "U.S. Bankruptcy Court, District of Delaware — In re FTX Trading Ltd., Case No. 22-11068",
        tags=["exchange", "insolvency"],
    ),
    _day(
        "svb-closure",
        "2023-03-10",
        "Silicon Valley Bank closed by regulators",
        "banking",
        "California regulators closed SVB and appointed the FDIC as receiver.",
        "FDIC press release, 10 March 2023",
        tags=["macro", "banking"],
    ),
    _day(
        "usdc-depeg",
        "2023-03-11",
        "USDC trades below $1 after SVB exposure disclosure",
        "stablecoin",
        "Circle disclosed reserves held at SVB; USDC traded below its peg before recovering.",
        "Circle public statement, 10–11 March 2023",
        assets=["USDC", "*"],
        tags=["stablecoin"],
    ),
    _day(
        "eth-shapella",
        "2023-04-12",
        "Ethereum Shanghai/Capella upgrade (staking withdrawals)",
        "protocol",
        "Enabled withdrawals of staked ETH.",
        "ethereum.org — Shanghai/Capella upgrade",
        scheduled=True,
        lead_days=14,
        assets=["ETH"],
        tags=["upgrade"],
    ),
    _day(
        "binance-doj-settlement",
        "2023-11-21",
        "Binance settles with U.S. authorities; CEO steps down",
        "regulation",
        "Binance pleaded guilty to U.S. charges; its CEO resigned as part of the settlement.",
        "U.S. Department of Justice press release, 21 November 2023",
        assets=["BNB", "*"],
        tags=["regulation", "exchange"],
    ),
    _day(
        "sec-spot-btc-etp",
        "2024-01-10",
        "SEC approves spot Bitcoin exchange-traded products",
        "regulation",
        "The U.S. SEC approved the listing of spot Bitcoin ETPs; trading began the next day.",
        "U.S. SEC — Statement on the approval of spot bitcoin ETPs, 10 January 2024",
        assets=["BTC", "*"],
        tags=["regulation", "etf"],
    ),
    _day(
        "eth-dencun",
        "2024-03-13",
        "Ethereum Dencun upgrade (EIP-4844)",
        "protocol",
        "Introduced blob transactions to lower rollup data costs.",
        "ethereum.org — Dencun upgrade",
        scheduled=True,
        lead_days=30,
        assets=["ETH"],
        tags=["upgrade"],
    ),
    _day(
        "us-election-2024",
        "2024-11-05",
        "U.S. presidential election",
        "politics",
        "General election day in the United States.",
        "U.S. Federal Election Commission calendar",
        scheduled=True,
        lead_days=365,
        tags=["macro", "politics"],
    ),
    _day(
        "bybit-hack-2025",
        "2025-02-21",
        "Bybit exchange hack (ETH cold wallet)",
        "security",
        "Attackers drained an Ethereum cold wallet of the Bybit exchange.",
        "Bybit public incident statement, 21 February 2025",
        assets=["ETH", "*"],
        tags=["exchange", "hack"],
    ),
    _day(
        "liquidation-cascade-2025-10-10",
        "2025-10-10",
        "Crypto liquidation cascade after U.S. tariff announcement",
        "market_structure",
        "Record derivatives liquidations followed a U.S. announcement of new tariffs on China.",
        "Exchange liquidation data and U.S. administration statements, 10 October 2025",
        tags=["liquidations", "macro"],
    ),
)


def seed_events(services: Services) -> int:
    """Insert or update the curated events. Idempotent by slug."""
    rows = [_fomc(d) for d in FOMC_DATES] + list(DOCUMENTED)
    n = 0
    with services.db.session() as s:
        existing = {e.slug: e for e in s.scalars(select(Event).where(Event.slug.in_([r["slug"] for r in rows])))}
        for r in rows:
            ev = existing.get(r["slug"])
            if ev is None:
                ev = Event(origin="documented", verification="curated", **r)
                s.add(ev)
                n += 1
            else:
                for k, v in r.items():
                    setattr(ev, k, v)
    return n


def all_seed_rows() -> list[dict[str, Any]]:
    return [_fomc(d) for d in FOMC_DATES] + list(DOCUMENTED)
