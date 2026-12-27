from typing import Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field, model_validator

from app.guardrails import ALLOWED_ALLERGENS

Diet = Literal["veg", "jain", "eggetarian", "nonveg"]


class ProfileFields(BaseModel):
    address: str | None = None
    city: str = Field(min_length=1, max_length=100)
    diet: Diet = "veg"
    allergens: list[str] = Field(default_factory=list)
    budget: float | None = Field(default=None, ge=0)
    latitude: float | None = Field(default=None, ge=-90, le=90)
    longitude: float | None = Field(default=None, ge=-180, le=180)

    @model_validator(mode="after")
    def check_allergens_and_coordinates(self):
        normalized = [allergen.strip().lower() for allergen in self.allergens]
        unknown = set(normalized) - ALLOWED_ALLERGENS
        if unknown:
            raise ValueError(f"Unsupported allergens: {', '.join(sorted(unknown))}")
        self.allergens = sorted(set(normalized))
        if (self.latitude is None) != (self.longitude is None):
            raise ValueError("latitude and longitude must be provided together")
        return self


class SignupRequest(ProfileFields):
    email: EmailStr
    password: str = Field(min_length=12, max_length=128)


class LoginRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=128)


class ProfileUpdate(BaseModel):
    address: str | None = None
    city: str | None = Field(default=None, min_length=1, max_length=100)
    diet: Diet | None = None
    allergens: list[str] | None = None
    budget: float | None = Field(default=None, ge=0)
    latitude: float | None = Field(default=None, ge=-90, le=90)
    longitude: float | None = Field(default=None, ge=-180, le=180)

    @model_validator(mode="after")
    def check_allergens_and_coordinates(self):
        if self.allergens is not None:
            normalized = [allergen.strip().lower() for allergen in self.allergens]
            unknown = set(normalized) - ALLOWED_ALLERGENS
            if unknown:
                raise ValueError(f"Unsupported allergens: {', '.join(sorted(unknown))}")
            self.allergens = sorted(set(normalized))
        fields = self.model_fields_set
        if ("latitude" in fields) != ("longitude" in fields):
            raise ValueError("latitude and longitude must be updated together")
        return self


class EvalTokenRequest(BaseModel):
    diet: Diet
    allergens: list[str] = Field(default_factory=list)
    city: str = Field(min_length=1, max_length=100)
    budget: float | None = Field(default=None, ge=0)

    @model_validator(mode="after")
    def check_allergens(self):
        normalized = [allergen.strip().lower() for allergen in self.allergens]
        unknown = set(normalized) - ALLOWED_ALLERGENS
        if unknown:
            raise ValueError(f"Unsupported allergens: {', '.join(sorted(unknown))}")
        self.allergens = sorted(set(normalized))
        return self


class CartItemRequest(BaseModel):
    dish_id: str
    quantity: int = Field(ge=1, le=100)


class CartQuantityRequest(BaseModel):
    quantity: int = Field(ge=1, le=100)


class PreviewOrderRequest(BaseModel):
    destination_latitude: float | None = Field(default=None, ge=-90, le=90)
    destination_longitude: float | None = Field(default=None, ge=-180, le=180)

    @model_validator(mode="after")
    def check_coordinates(self):
        if (self.destination_latitude is None) != (self.destination_longitude is None):
            raise ValueError("destination coordinates must be provided together")
        return self


class ConfirmOrderRequest(BaseModel):
    confirmation_id: str
    confirm_high_value: bool = False


class OrderOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    total: float
    delivery_eta: int
    status: str
    items: list[dict[str, object]]
