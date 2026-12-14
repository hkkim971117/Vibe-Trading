"""Korean-market (KRX) daily screening pipeline.

A KOSPI/KOSDAQ end-of-day funnel that combines ideas from five open-source
trading projects, rebuilt on Korean market rules:

    universe -> market gate -> investor-flow streak -> DART filing filter
             -> VCP chart score -> KRX trade plan -> score-weighted sizing
             -> risk checklist

Prices follow the KRX tick grid and +/-30% limit procedure from
``backtest.engines.korea_equity``; costs default to the 2026 sell-side tax.

This package only screens and plans. It never places orders: ``orders_sent``
in every result is 0, and any later order step must go to a KIS *paper*
(모의투자) profile behind a human yes.
"""

from kr_pipeline.pipeline import PipelineConfig, run_pipeline, write_report
from kr_pipeline.snapshot import MarketSnapshot

__all__ = ["MarketSnapshot", "PipelineConfig", "run_pipeline", "write_report"]
