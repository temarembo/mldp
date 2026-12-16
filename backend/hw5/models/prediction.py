from pydantic import BaseModel, ConfigDict, Field


class PredictionRequest(BaseModel):
    model_config = ConfigDict(strict=True)

    seller_id: int
    is_verified_seller: bool
    item_id: int = Field(gt=0, le=2_147_483_647)
    name: str
    description: str
    category: int
    images_qty: int = Field(ge=0)
