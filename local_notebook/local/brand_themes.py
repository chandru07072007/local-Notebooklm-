"""Locked Brand Themes and Slide Master design tokens aligned with executive presentation craft."""
from typing import Dict, List, Optional
from pydantic import BaseModel


ICON_KEYS = ("spark", "flow", "layers", "cpu", "database", "shield", "search", "chart")


class BrandTheme(BaseModel):
    """Locked visual consistency tokens for Slide Master rendering, PPTX/PDF, and HTML export."""

    id: str
    name: str
    brand_label: str = "LOCAL NOTEBOOK"
    title_bg: str
    dark_card_bg: str
    surface_bg: str
    secondary: str
    accent: str
    accent_soft: str
    text_primary: str
    text_muted: str
    border: str
    badge_bg: str
    badge_fg: str
    title_fg: str
    header_font: str = "Cambria"
    body_font: str = "Calibri"
    margin_x: int = 40
    margin_y: int = 28
    grid_columns: int = 12


BRAND_THEMES: Dict[str, BrandTheme] = {
    "midnight_executive": BrandTheme(
        id="midnight_executive",
        name="Midnight Executive",
        title_bg="#1E2761",
        dark_card_bg="#28357A",
        surface_bg="#FFFFFF",
        secondary="#CADCFC",
        accent="#2563EB",
        accent_soft="#EFF6FF",
        text_primary="#1E293B",
        text_muted="#475569",
        border="#DBEAFE",
        badge_bg="#DBEAFE",
        badge_fg="#1E40AF",
        title_fg="#FFFFFF",
    ),
    "forest_moss": BrandTheme(
        id="forest_moss",
        name="Forest & Moss",
        title_bg="#2C5F2D",
        dark_card_bg="#39753B",
        surface_bg="#FFFFFF",
        secondary="#97BC62",
        accent="#2C5F2D",
        accent_soft="#F1F7EE",
        text_primary="#1B3B1C",
        text_muted="#4B5563",
        border="#D8EAD2",
        badge_bg="#E2F0DC",
        badge_fg="#1F4A20",
        title_fg="#FFFFFF",
    ),
    "coral_energy": BrandTheme(
        id="coral_energy",
        name="Coral Energy",
        title_bg="#2F3C7E",
        dark_card_bg="#3D4B94",
        surface_bg="#FFFFFF",
        secondary="#F9E795",
        accent="#F96167",
        accent_soft="#FFF1F2",
        text_primary="#1E293B",
        text_muted="#475569",
        border="#FFE4E6",
        badge_bg="#FFE4E6",
        badge_fg="#BE123C",
        title_fg="#FFFFFF",
    ),
    "ocean_gradient": BrandTheme(
        id="ocean_gradient",
        name="Ocean Deep",
        title_bg="#21295C",
        dark_card_bg="#2D3875",
        surface_bg="#FFFFFF",
        secondary="#1C7293",
        accent="#065A82",
        accent_soft="#ECFEFF",
        text_primary="#0F172A",
        text_muted="#475569",
        border="#CFFAFE",
        badge_bg="#E0F2FE",
        badge_fg="#065A82",
        title_fg="#FFFFFF",
    ),
    "teal_trust": BrandTheme(
        id="teal_trust",
        name="Teal Trust",
        title_bg="#0F4C5C",
        dark_card_bg="#186073",
        surface_bg="#FFFFFF",
        secondary="#00A896",
        accent="#028090",
        accent_soft="#ECFEF9",
        text_primary="#0F172A",
        text_muted="#4B5563",
        border="#CCFBF1",
        badge_bg="#CCFBF1",
        badge_fg="#0F766E",
        title_fg="#FFFFFF",
    ),
    "berry_executive": BrandTheme(
        id="berry_executive",
        name="Berry Executive",
        title_bg="#6D2E46",
        dark_card_bg="#823A55",
        surface_bg="#FFFFFF",
        secondary="#A26769",
        accent="#6D2E46",
        accent_soft="#FDF2F4",
        text_primary="#2D1620",
        text_muted="#5C4B51",
        border="#FCE7F3",
        badge_bg="#FCE7F3",
        badge_fg="#831843",
        title_fg="#FFFFFF",
    ),
    "midnight_plum": BrandTheme(
        id="midnight_plum",
        name="Midnight Plum",
        title_bg="#1A1429",
        dark_card_bg="#281F3E",
        surface_bg="#FFFFFF",
        secondary="#DDD6FE",
        accent="#7C3AED",
        accent_soft="#F5F3FF",
        text_primary="#171323",
        text_muted="#6B6478",
        border="#E6E0F0",
        badge_bg="#EDE9FE",
        badge_fg="#5B21B6",
        title_fg="#FFFFFF",
    ),
    "executive_slate": BrandTheme(
        id="executive_slate",
        name="Executive Slate",
        title_bg="#0F172A",
        dark_card_bg="#1E293B",
        surface_bg="#FFFFFF",
        secondary="#93C5FD",
        accent="#2563EB",
        accent_soft="#EFF6FF",
        text_primary="#0F172A",
        text_muted="#475569",
        border="#DBEAFE",
        badge_bg="#DBEAFE",
        badge_fg="#1D4ED8",
        title_fg="#F8FAFC",
    ),
    "emerald_research": BrandTheme(
        id="emerald_research",
        name="Emerald Research",
        title_bg="#064E3B",
        dark_card_bg="#0A644C",
        surface_bg="#FFFFFF",
        secondary="#A7F3D0",
        accent="#059669",
        accent_soft="#ECFDF5",
        text_primary="#064E3B",
        text_muted="#4B5563",
        border="#D1FAE5",
        badge_bg="#D1FAE5",
        badge_fg="#047857",
        title_fg="#FFFFFF",
    ),
    "minimal_ivory": BrandTheme(
        id="minimal_ivory",
        name="Minimal Charcoal",
        title_bg="#212121",
        dark_card_bg="#36454F",
        surface_bg="#FFFFFF",
        secondary="#FDE68A",
        accent="#D97706",
        accent_soft="#F8FAFC",
        text_primary="#1C1917",
        text_muted="#57534E",
        border="#E5E7EB",
        badge_bg="#FEF3C7",
        badge_fg="#B45309",
        title_fg="#FAFAFA",
    ),
}


def list_brand_themes() -> List[BrandTheme]:
    """Returns ordered built-in locked Brand Themes."""
    return list(BRAND_THEMES.values())


def get_brand_theme(theme_id: str, brand_label: Optional[str] = None) -> BrandTheme:
    """Resolves a locked BrandTheme by id with optional custom brand footer label."""
    base = BRAND_THEMES.get(theme_id) or BRAND_THEMES["midnight_plum"]
    if brand_label and brand_label.strip():
        return base.model_copy(update={"brand_label": brand_label.strip()})
    return base
