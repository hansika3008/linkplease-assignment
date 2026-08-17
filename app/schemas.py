from typing import Optional

from pydantic import BaseModel, ConfigDict, Field


class RuleCreate(BaseModel):
    keyword: str
    dm_message: str


class CommentUser(BaseModel):
    user_id: str
    username: Optional[str] = None


class CommentData(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    comment_id: Optional[str] = None
    post_id: Optional[str] = None
    text: Optional[str] = None
    created_at: Optional[str] = None
    from_user: Optional[CommentUser] = Field(
        default=None,
        alias="from"
    )


class WebhookEvent(BaseModel):
    event_id: str
    event_type: str
    sent_at: Optional[str] = None
    data: CommentData