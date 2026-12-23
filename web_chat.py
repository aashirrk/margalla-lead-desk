"""Margalla Estates web chat for leads (Streamlit).

Run: uv run streamlit run web_chat.py
(the Margalla Lead Server must be running: uv run python margalla_server.py --http)

All the thinking is reused, not copied:
- agent.py: rules, Gemini loop, 5-turn cap, reply checks, server client.
- slack_bot.py: the "reply yes before a visit/handoff is sent" gate and the rate limit.
"""

import base64
import html
import uuid

import streamlit as st

import agent
import guards
from slack_bot import MargallaSlackBot, ThreadState

OFFLINE_MESSAGE = "Our assistant is offline. Please try again shortly."
SENT_MESSAGE = "Request sent to our team. They'll confirm with you."
SLOW_DOWN_MESSAGE = "Please slow down. You can send up to 5 messages a minute."
MAX_CHARS = 500
TOO_LONG_MESSAGE = f"Please keep your message under {MAX_CHARS} characters."
ERROR_MESSAGE = "Sorry, something went wrong. Please try again."


@st.cache_resource(show_spinner=False)
def get_bot() -> MargallaSlackBot:
    """One shared server connection and Gemini client. Each session keeps its own memory."""
    bot = MargallaSlackBot(post=lambda *args: None, sent_message=SENT_MESSAGE)
    return bot.__enter__()  # connects to the server; raises if it isn't running


def load_bot() -> MargallaSlackBot | None:
    """Return the shared bot, or None if the server (or config) isn't available."""
    try:
        bot = get_bot()
    except Exception as exc:  # server down, timeout, missing key in .env...
        print(f"[web offline] {type(exc).__name__}: {exc}")
        return None
    # If the server stopped since we connected, drop the old connection and retry once.
    if not (bot.mcp and bot.mcp._thread and bot.mcp._thread.is_alive()):
        get_bot.clear()
        try:
            return get_bot()
        except Exception as exc:
            print(f"[web offline] {type(exc).__name__}: {exc}")
            return None
    return bot


def respond(text: str) -> str:
    """Answer, then clean the reply (private numbers, outside links, HTML) before showing it."""
    return guards.clean_reply(_respond(text), st.session_state.session_id)


def _respond(text: str) -> str:
    """Run the guards, then the shared agent. Always returns text for the lead."""
    session_id = st.session_state.session_id
    print(f"[web incoming] session={session_id}: {text[:MAX_CHARS]}")

    # Guard 1: rate limit (guards.py, shared with the Slack bot), before any Gemini call.
    if not guards.allow_message(session_id):
        return SLOW_DOWN_MESSAGE
    bot = load_bot()
    if bot is None:
        return OFFLINE_MESSAGE
    # Guard 2: long messages are refused without calling Gemini.
    if len(text) > MAX_CHARS:
        print(f"[too long] session={session_id}: {len(text)} characters")
        return TOO_LONG_MESSAGE

    try:
        reply = bot.answer_message(st.session_state.thread, session_id, text, session_id)
    except agent.ServerNotRunningError:
        get_bot.clear()
        return OFFLINE_MESSAGE
    except Exception as exc:
        print(f"[web error] session={session_id}: {type(exc).__name__}: {exc}")
        if not (bot.mcp._thread and bot.mcp._thread.is_alive()):
            get_bot.clear()
            return OFFLINE_MESSAGE
        return ERROR_MESSAGE
    print(f"[web reply] session={session_id}: {reply}")
    return reply


# ---------- page ----------
# Looks only: nothing below changes the tools, the rules or the guards.
# The search bar and cards are plain code, so browsing makes no AI calls.

LEAD_ICON = ":material/person:"
DESK_ICON = ":material/real_estate_agent:"
WELCOME = (
    "Assalam o Alaikum! I'm the Margalla Estates assistant.\n"
    "Ask me about any property here, in English or Roman Urdu."
)
EXAMPLES = ["Plots in DHA Phase 2 under 3 crore?", "G-11 mein flat rent par chahiye"]
TALK_TO_PERSON = "I'd like to talk to a person on your team."
ANY_PRICE = "Any price"
PRICE_LIMITS = {
    "Buy": {"Up to 1 crore": 10_000_000, "Up to 3 crore": 30_000_000, "Up to 5 crore": 50_000_000},
    "Rent": {"Up to 1 lakh": 100_000, "Up to 2 lakh": 200_000, "Up to 5 lakh": 500_000},
}
# Fixed styling and drawings written by us. No lead text or AI reply ever goes in here.
STYLE = """<style>
.block-container {max-width: 1240px; padding-top: 4.4rem; padding-bottom: 2rem;}
.top {display: flex; align-items: center; gap: .7rem; padding-bottom: .9rem;}
.logo {width: 38px; height: 38px; border-radius: 9px; background: #F2B705; display: grid; place-items: center;}
.brand {font-size: 1.25rem; font-weight: 700; color: #24262B; line-height: 1.1;}
.brand span {display: block; font-size: .8rem; font-weight: 400; color: #666A73;}
.hero {background: #FFD84D; border-radius: 14px; padding: 1.7rem 2rem; overflow: hidden; position: relative;}
.hero h1 {color: #24262B; font-size: 2.1rem; font-weight: 700; line-height: 1.2; margin: 0; padding: 0;}
.hero p {color: #3E3A28; font-size: 1.05rem; margin: .4rem 0 0;}
.hero img {position: absolute; right: 0; bottom: 0; height: 100%;}
.hero-text {position: relative; z-index: 1;}
.pill {font-size: .76rem; font-weight: 600; padding: .16rem .6rem; border-radius: 99px; white-space: nowrap;}
.pill.rent {background: #1766B5; color: #FFFFFF;}
.pill.sale {background: #24262B; color: #FFD84D;}
.price {font-size: 1.12rem; font-weight: 700; color: #24262B; line-height: 1.3;}
.place {font-size: .92rem; color: #3F424A;}
.foot {font-size: .82rem; color: #666A73; margin-top: .15rem;}
.foot .ok {color: #1B7A43; font-weight: 600; margin-left: .4rem;}
.foot .held {color: #B4540A; font-weight: 600; margin-left: .4rem;}
.strip {height: 60px; border-radius: 9px; display: flex; align-items: center; justify-content: space-between; padding: 0 .8rem; margin-bottom: .6rem;}
.strip.rent {background: linear-gradient(100deg, #E2EEFA, #C3DCF5);} .strip.sale {background: linear-gradient(100deg, #FFF3C9, #FFE07A);}
.steps {display: grid; grid-template-columns: repeat(3, 1fr); gap: 1rem; margin-top: .4rem;}
.steps div {background: #F6F6F3; border-radius: 10px; padding: .8rem 1rem; font-size: .92rem; color: #4A4D55;}
.steps b {display: block; color: #24262B;}
[class*="st-key-visit-"] button:not(:disabled) {color: #24262B !important;}
[class*="st-key-visit-"] button:not(:disabled):is(:hover, :focus) {background: #FFD84D !important;}
[data-testid="stChatMessage"] [data-testid="stText"] {font-family: inherit; white-space: pre-wrap;}
button[data-variant="segmented_control"][aria-checked="true"], button[data-variant="segmented_control"][aria-checked="true"] * {color: #24262B !important; font-weight: 600;}
@media (max-width: 640px) {.hero img {opacity: .25;} .steps {grid-template-columns: 1fr;}}
</style>"""


def picture(shapes: str, width: int, height: int) -> str:
    """Turn one of our own drawings into an <img> tag."""
    svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
        f'viewBox="0 0 {width} {height}">{shapes}</svg>'
    )
    return f'<img alt="" src="data:image/svg+xml;base64,{base64.b64encode(svg.encode()).decode()}">'


LOGO = picture('<path d="M2 20 9 7l4 7 2.5-4L22 20z" fill="#24262B"/>', 24, 24)
HILLS = picture(
    """<path d="M0 160 90 70l50 45 75-85 80 80 45-40 80 90z" fill="#F2B705"/>
<path d="M120 160l80-60 60 40 60-50 100 70z" fill="#D99E00"/>
<path d="M270 160v-42l34-26 34 26v42z" fill="#FFF8E0"/>
<path d="M262 120l42-33 42 33" fill="none" stroke="#24262B" stroke-width="5"/>
<path d="M296 160v-24h16v24z" fill="#24262B"/>""", 420, 160,
)
HEADER = f"""<div class="top"><div class="logo">{LOGO}</div>
<div class="brand">Margalla Estates<span>Property in Islamabad</span></div></div>
<div class="hero">{HILLS}<div class="hero-text"><h1>Buy or rent in Islamabad</h1>
<p>Search our listings, then ask or request a visit in the chat.</p></div></div>"""
STEPS = """<div class="steps">
<div><b>1. Pick a property</b>Search, or ask in the chat.</div>
<div><b>2. Check and say yes</b>You see your request before it is sent.</div>
<div><b>3. Our team confirms</b>A person contacts you about the visit.</div></div>"""

def price_text(listing: dict) -> str:
    """28000000 -> 'PKR 2.8 crore'; rents get '/ month'."""
    price = listing["price_pkr"]
    if price >= 10_000_000:
        text = f"PKR {price / 10_000_000:g} crore"
    elif price >= 100_000:
        text = f"PKR {price / 100_000:g} lakh"
    else:
        text = f"PKR {price:,}"
    return f"{text} / month" if listing["buy_or_rent"] == "rent" else text


# One thin-line drawing per kind of property (we have no photos).
ART = {
    "house": '<path d="M5 22 24 8l19 14"/><path d="M10 19v21h28V19"/><path d="M20 40V28h8v12"/><path d="M33 14V8h4v9"/>',
    "flat": '<path d="M9 41V8h18v33"/><path d="M27 18h12v23"/><path d="M5 41h38"/>'
    '<path d="M15 15h6M15 22h6M15 29h6M32 25h3M32 32h3"/>',
    "plot": '<path d="M6 34 24 24l18 10-18 10z"/><path d="M24 34V6"/><path d="M24 7h13l-4 5 4 5H24"/>',
    "commercial": '<path d="M9 22v19h30V22"/><path d="M6 20 10 8h28l4 12z"/><path d="M15 28h9v7h-9zM30 41V28h5"/><path d="M18 8l-2 12M30 8l2 12"/>',
}


def line_icon(property_type: str, size: int) -> str:
    """The drawing for this kind of property, as an <img> tag."""
    shapes = ART.get(property_type.lower(), ART["house"])
    svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{size}" height="{size}" viewBox="0 0 48 48" '
        'fill="none" stroke="#24262B" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">'
        f"{shapes}</svg>"
    )
    return f'<img alt="" src="data:image/svg+xml;base64,{base64.b64encode(svg.encode()).decode()}">'


def card_html(listing: dict) -> str:
    """The top of a card. Text from the listings file is escaped, so it can't act as HTML."""
    safe = {key: html.escape(str(value)) for key, value in listing.items()}
    rent = listing["buy_or_rent"] == "rent"
    deal = "rent" if rent else "sale"
    status = "ok" if listing["status"].lower() == "available" else "held"
    pill = f'<span class="pill {deal}">For {deal}</span>'
    icon = line_icon(listing["property_type"], 40)
    price = f'<div class="price">{html.escape(price_text(listing))}</div>'
    place = f'<div class="place">{safe["property_type"].capitalize()} in {safe["area"]} · {safe["size"]}</div>'
    foot = f'<div class="foot">{safe["listing_id"]} <span class="{status}">{safe["status"].capitalize()}</span></div>'
    return (
        f'<div class="strip {deal}">{icon}{pill}</div>{price}{place}{foot}'
    )


def show_search(listings: list[dict]) -> list[dict]:
    """The search bar. Returns the listings that match it."""
    with st.container(border=True):
        deal_box, type_box, area_box, price_box = st.columns(4)
        deal = deal_box.segmented_control("Looking to", ["All", "Buy", "Rent"], default="All")
        types = sorted({row["property_type"].capitalize() for row in listings})
        kind = type_box.selectbox("Property type", ["All types", *types])
        area = area_box.selectbox("Area", ["All areas", *sorted({row["area"] for row in listings})])
        limits = PRICE_LIMITS.get(deal or "", {})
        limit = price_box.selectbox(
            "Price", [ANY_PRICE, *limits], disabled=not limits, help="Pick Buy or Rent first."
        )
    return [
        row
        for row in listings
        if (deal not in PRICE_LIMITS or row["buy_or_rent"] == deal.lower())
        and (kind == "All types" or row["property_type"].capitalize() == kind)
        and (area == "All areas" or row["area"] == area)
        and row["price_pkr"] <= limits.get(limit, float("inf"))
    ]


def show_card(listing: dict) -> str | None:
    """One property card. Returns the chat message if a button is clicked."""
    listing_id = listing["listing_id"]
    available = listing["status"].lower() == "available"
    message = None
    with st.container(border=True):
        st.html(card_html(listing))
        ask, visit = st.columns(2)
        if ask.button("Ask", key=f"ask-{listing_id}", width="stretch"):
            message = f"Tell me about {listing_id}. Is it still available?"
        if visit.button(
            "Request visit", key=f"visit-{listing_id}", type="primary",
            width="stretch", disabled=not available,
        ):
            message = f"I'd like to visit {listing_id}."
    return message


st.set_page_config(page_title="Margalla Estates", page_icon="🏡", layout="wide")

# Each browser session gets its own id, Gemini memory and message list.
if "session_id" not in st.session_state:
    st.session_state.session_id = f"web-{uuid.uuid4().hex[:8]}"
    st.session_state.thread = ThreadState()
    st.session_state.messages = []

st.html(STYLE + HEADER)
clicked = None
listings, problem = agent.load_listings()  # never returns owner details or notes
found = show_search(listings or [])
cards_side, chat_side = st.columns([3, 2], gap="medium")

with cards_side:
    if problem:
        st.write("Listings can't be shown right now. You can still ask in the chat.")
    else:
        st.markdown(f"**{len(found)} {'property' if len(found) == 1 else 'properties'}**")
        if not found:
            st.write("Nothing matches that search. Try another area or a higher price.")
    with st.container(height=620, border=False):
        grid = st.columns(2)
        for number, listing in enumerate(found):
            with grid[number % 2]:
                clicked = show_card(listing) or clicked

with chat_side:
    title, person, new_chat = st.columns([3, 3, 2], vertical_alignment="center")
    title.markdown("**Chat with us**")
    if person.button("Talk to a person", icon=":material/support_agent:", width="stretch"):
        clicked = TALK_TO_PERSON
    # Clears the chat only. The session id stays, so the message limit still counts.
    if new_chat.button("New chat", width="stretch"):
        st.session_state.thread = ThreadState()
        st.session_state.messages = []
        st.rerun()

    chat_box = st.container(height=560, border=True)
    with chat_box:
        with st.chat_message("assistant", avatar=DESK_ICON):
            st.text(WELCOME)
        # st.text shows plain text: no HTML and no Markdown is ever rendered.
        for role, content in st.session_state.messages:
            with st.chat_message(role, avatar=LEAD_ICON if role == "user" else DESK_ICON):
                st.text(content)
        # Example questions, only before the first message.
        examples = st.empty()
        if not st.session_state.messages:
            with examples.container():
                for example in EXAMPLES:
                    if st.button(example, key=example, width="stretch"):
                        clicked = example

    prompt = st.chat_input("Type your message...") or clicked
    if prompt and prompt.strip():
        examples.empty()
        prompt = prompt.strip()
        st.session_state.messages.append(("user", prompt))
        with chat_box:
            with st.chat_message("user", avatar=LEAD_ICON):
                st.text(prompt)
            with st.chat_message("assistant", avatar=DESK_ICON):
                with st.spinner("Checking our listings..."):
                    answer = respond(prompt)
                st.text(answer)
        st.session_state.messages.append(("assistant", answer))

st.html(STEPS)
st.caption("Demo for Edversity: all listings are made up.")
