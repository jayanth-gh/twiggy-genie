from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, model_validator


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class SearchRestaurantsInput(StrictModel):
    city: str | None = None
    cuisine: str | None = None
    limit: int = Field(default=20, ge=1, le=50)


class GetMenuInput(StrictModel):
    restaurant_id: str = Field(min_length=1, max_length=16)


class AddToCartInput(StrictModel):
    dish_id: str = Field(min_length=1, max_length=16)
    quantity: int = Field(ge=1, le=100)


class PreviewOrderInput(StrictModel):
    destination_latitude: float | None = Field(default=None, ge=-90, le=90)
    destination_longitude: float | None = Field(default=None, ge=-180, le=180)

    @model_validator(mode="after")
    def require_coordinate_pair(self):
        if (self.destination_latitude is None) != (self.destination_longitude is None):
            raise ValueError("destination coordinates must be provided together")
        return self


class PlaceOrderInput(StrictModel):
    confirmation_id: str = Field(min_length=1, max_length=36)
    confirm_high_value: bool = False


class TrackOrderInput(StrictModel):
    order_id: int = Field(gt=0)


class CancelOrderInput(StrictModel):
    order_id: int = Field(gt=0)


class RestaurantOutput(StrictModel):
    id: str
    name: str
    city: str
    cuisine: str
    description: str
    lat: float
    lng: float
    rating: float
    open_hours: str
    is_open: bool
    price_band: int


class DishOutput(StrictModel):
    id: str
    restaurant_id: str
    name: str
    veg_type: str
    jain_friendly: bool
    spice_level: int
    allergens: list[str]
    price: int
    prep_minutes: int
    rating: float


class SearchRestaurantsOutput(StrictModel):
    restaurants: list[RestaurantOutput]


class GetMenuOutput(StrictModel):
    restaurant: RestaurantOutput
    dishes: list[DishOutput]


class CartLineOutput(StrictModel):
    dish_id: str
    name: str
    restaurant_id: str
    restaurant_name: str
    quantity: int
    unit_price: int
    line_total: int


class CartOutput(StrictModel):
    items: list[CartLineOutput]
    total: float


class PreviewOrderOutput(StrictModel):
    items: list[CartLineOutput]
    total: float
    delivery_eta: int
    confirmation_id: str
    confirmation_expires_at: datetime
    requires_high_value_confirmation: bool


class OrderOutput(StrictModel):
    id: int
    total: float
    delivery_eta: int
    status: str
    items: list[CartLineOutput]


class OrderEventOutput(StrictModel):
    status: str
    created_at: datetime


class TrackOrderOutput(OrderOutput):
    created_at: datetime
    events: list[OrderEventOutput]
