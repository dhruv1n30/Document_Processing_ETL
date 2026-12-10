from pydantic import Field, BaseModel

# ---- Gemini structured-output schemas (passed as response_schema) ----


class VisionBlock(BaseModel):
    kind: str = Field(description="One of: 'text', 'table', 'figure'.")
    title: str | None = Field(None, description='Heading or caption of this block, if there is one.')
    text: str | None = Field(None, description="Paragraph text (kind 'text') or description (kind 'figure').")
    rows: list[list[str]] | None = Field(None, description="Table rows (kind 'table'). First row is the header.")
    box: list[int] | None = Field(None, description='[ymin, xmin, ymax, xmax] on a 0-1000 scale.')


class PageVision(BaseModel):
    blocks: list[VisionBlock]


class DocProfile(BaseModel):
    title: str | None = Field(None, description='Official title of the document.')
    company: str | None = Field(None, description='Company or organisation the document is about.')
    document_type: str | None = Field(None, description='For example: 10-K annual report, technical manual.')
    period: str | None = Field(None, description='Fiscal year or period covered, for example FY2022.')
    entities: list[str] = Field(default_factory=list, description='Up to 10 key people, companies, products, places.')
    summary: str | None = Field(None, description='Two sentence summary.')


# ---- API request models ----


class QueryRequest(BaseModel):
    question: str = Field(min_length=3, max_length=1000)
    document_ids: list[str] | None = Field(None, description='Leave empty to search every ready document.')
