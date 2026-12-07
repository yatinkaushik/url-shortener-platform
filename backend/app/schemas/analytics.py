from datetime import datetime
from typing import Literal, Optional

from pydantic import BaseModel


class TimeSeriesPointResponse(BaseModel):
    bucket_utc: datetime
    clicks: int
    estimated_unique_visitors: int


class BreakdownItemResponse(BaseModel):
    name: str
    clicks: int
    estimated_unique_visitors: int


class TopLinkAnalyticsResponse(BaseModel):
    short_code: str
    title: Optional[str] = None
    clicks: int
    estimated_unique_visitors: int


class AnalyticsOverviewResponse(BaseModel):
    start_date: datetime
    end_date: datetime
    granularity: Literal["hour", "day"]
    include_bots: bool
    retention_days: int
    total_clicks: int
    human_clicks: int
    bot_clicks: int
    estimated_unique_visitors: int
    unique_visitors_method: str
    daily_average_clicks: float
    peak_bucket: Optional[TimeSeriesPointResponse] = None
    timeseries: list[TimeSeriesPointResponse]
    referrers: list[BreakdownItemResponse]
    browsers: list[BreakdownItemResponse]
    devices: list[BreakdownItemResponse]
    operating_systems: list[BreakdownItemResponse]
    top_links: list[TopLinkAnalyticsResponse]
    deleted_links_included: bool = True


class LinkAnalyticsResponse(BaseModel):
    short_code: str
    short_url: str
    title: Optional[str] = None
    status: Literal["active", "expired", "deactivated"]
    start_date: datetime
    end_date: datetime
    granularity: Literal["hour", "day"]
    include_bots: bool
    retention_days: int
    total_clicks: int
    human_clicks: int
    bot_clicks: int
    estimated_unique_visitors: int
    unique_visitors_method: str
    daily_average_clicks: float
    peak_bucket: Optional[TimeSeriesPointResponse] = None
    timeseries: list[TimeSeriesPointResponse]
    referrers: list[BreakdownItemResponse]
    browsers: list[BreakdownItemResponse]
    devices: list[BreakdownItemResponse]
    operating_systems: list[BreakdownItemResponse]
