from pydantic import BaseModel, ConfigDict, Field


class SimplePredictionRequest(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    item_id: int = Field(gt=0, le=2_147_483_647)
