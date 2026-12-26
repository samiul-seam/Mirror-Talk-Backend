"""Small OpenAI-compatible adapter and safe local fallback for development."""
import json
import re
import requests
from django.conf import settings


def complete(messages, temperature=0.4):
    if not settings.LLM_API_KEY:
        return None
    try:
        response = requests.post(
            settings.LLM_BASE_URL.rstrip('/') + '/chat/completions',
            headers={'Authorization': f'Bearer {settings.LLM_API_KEY}'},
            json={'model': settings.LLM_MODEL, 'messages': messages, 'temperature': temperature},
            timeout=45,
        )
        response.raise_for_status()
        return response.json()['choices'][0]['message']['content'].strip()
    except requests.RequestException:
        return None


def memories_for(user, query='', limit=8):
    # Memory's default reverse relation is memory_set; query by owner directly
    # so this service does not depend on a custom related_name.
    from memory.models import Memory
    rows = list(Memory.objects.filter(owner=user).order_by('-created_at'))
    if query:
        stop_words = {
            'কি', 'কী', 'তুমি', 'তোমার', 'আপনি', 'সে', 'তার', 'হলো', 'হয়', 'হয়',
            'করে', 'করো', 'পছন্দ', 'পছন্দের', 'ভালো', 'লাগে', 'আমার', 'আমি', 'কিনা',
            'does', 'do', 'you', 'your', 'he', 'she', 'is', 'are', 'the', 'a', 'an',
            'like', 'likes', 'love', 'loves', 'prefer', 'favorite', 'favourite', 'what',
            'about', 'me', 'my', 'know', 'remember', 'সম্পর্কে', 'জানো', 'জানি', 'মনে',
        }
        terms = {w.lower() for w in re.findall(r'\w+', query) if len(w) > 1 and w.lower() not in stop_words}
        if terms:
            ranked = sorted(rows, key=lambda m: sum(t in m.text.lower() for t in terms), reverse=True)
            rows = [memory for memory in ranked if any(term in memory.text.lower() for term in terms)]
    return [m.text for m in rows[:limit]]


def answer_as_owner(owner, query, history=()):
    memory = memories_for(owner, query)
    name = owner.full_name or owner.username
    normalized = query.strip().lower()
    greetings = ('হাই', 'হ্যালো', 'আসসালামু আলাইকুম', 'সালাম', 'hi', 'hello', 'hey')
    if any(normalized == greeting or normalized.startswith(greeting + ' ') for greeting in greetings):
        return f'হাই! আমি {name}-এর AI সহকারী। কীভাবে সাহায্য করতে পারি?'
    if any(phrase in normalized for phrase in ('কেমন আছো', 'কেমন আছেন', 'how are you')):
        return f'{name} ভালো আছে কি না সে বিষয়ে আমার কাছে আপডেট নেই, তবে তোমার মেসেজটা ওকে জানাতে পারো।'
    is_personal_question = bool(re.search(
        r'\?|\b(?:do|does|did|is|are|was|were|what|which|who|where|when|how)\b|(?:কি|কী|কিনা|কীভাবে)',
        normalized,
        re.IGNORECASE,
    ))
    if is_personal_question and not memory:
        return f"{name} সম্পর্কে এই নির্দিষ্ট তথ্যটি আমার জানা নেই।"
    prompt = f"You are the personal AI twin of {name}, replying to their friend. Be natural and concise. Use only confirmed facts below about {name}; do not infer preferences or commitments. If the exact fact is not in memory, clearly say you do not know. Never agree to attend, promise, send, bring, or do anything on {name}'s behalf. Match the friend's language. Confirmed memories: {json.dumps(memory, ensure_ascii=False)}. Profile bio: {owner.bio or 'not provided'}."
    messages = [{'role': 'system', 'content': prompt}]
    messages.extend(history[-12:])
    messages.append({'role': 'user', 'content': query})
    reply = complete(messages)
    if reply:
        if _asks_for_commitment(query) and _contains_commitment(reply):
            return f"আমি {name}-এর AI twin, তাই ওর হয়ে কোনো পরিকল্পনা বা প্রতিশ্রুতি নিশ্চিত করতে পারি না। {name}-কে সরাসরি জিজ্ঞেস করো।"
        return reply
    if memory:
        return f"{name} সম্পর্কে আমার সংরক্ষিত তথ্য অনুযায়ী: {memory[0]}"
    return f"আমি {name} সম্পর্কে এই তথ্যটি এখনও জানি না। {name}-কে তাঁর AI চ্যাটে এটি জানাতে বলুন।"


def _asks_for_commitment(text):
    patterns = (
        r'\b(?:can you|will you|are you (?:free|available|coming)|are you going to|please (?:come|send|bring|do))\b',
        r'(?:তুমি|আপনি).*(?:আসবে|আসবেন|যাবে|যাবেন|করবে|করবেন|খেলবে|খেলবেন|দেখা করবে|পাঠাবে|পাঠাবেন|নিয়ে আসবে|নিয়ে আসবেন)',
        r'(?:চলো|চলুন).*(?:দেখা|খেলা|যাওয়া|আসা)',
    )
    return any(re.search(pattern, text or '', re.IGNORECASE) for pattern in patterns)


def _contains_commitment(text):
    patterns = (
        r"\b(?:i'?ll|i will|count me in|i can come|i can join|i'll send|i will send|see you then)\b",
        r'(?:আমি|হ্যাঁ,? আমি).*(?:আসব|আসবো|আসছি|যাব|যাবো|যাচ্ছি|করব|করবো|খেলব|খেলবো|পাঠাব|পাঠাবো|দেব|দেবো|নিয়ে আসব|যোগ দেব|পারব)',
    )
    return any(re.search(pattern, text or '', re.IGNORECASE) for pattern in patterns)


def extract_explicit_memories(text):
    """Extract only direct memory instructions and clear first-person preferences."""
    value = text.strip().rstrip('।.!?')
    patterns = (
        r'^(?:মনে রাখো|মনে রেখো|মেমোরিতে রাখো|সেভ করে রাখো)(?:\s+যে)?\s*[:,]?\s*(.+)$',
        r'^(?:remember(?:\s+that)?|save(?:\s+this)?(?:\s+to\s+memory)?|keep\s+in\s+mind)\s*[:,]?\s*(.+)$',
        r'^(আমি\s+.+?(?:পছন্দ করি না|অপছন্দ করি|পছন্দ করি|ভালোবাসি|ভালবাসি|ভালো লাগে))$',
        r'^(আমার\s+.+?(?:পছন্দ|ভালো লাগে|প্রিয়|প্রিয়).*)$',
        r'^(?:i\s+(?:like|love|prefer|enjoy|am\s+allergic\s+to)\s+.+|my\s+(?:favorite|favourite)\s+.+)$',
    )
    for pattern in patterns:
        match = re.match(pattern, value, flags=re.IGNORECASE)
        if match:
            fact = match.group(1).strip() if match.lastindex else value
            return [fact[:500]] if fact else []
    return []


def answer_personal_assistant(owner, query, history=(), saved_memories=()):
    """Reply as the owner's private helper, not as the owner replying to a stranger."""
    name = owner.full_name or owner.username
    memories = memories_for(owner, query)
    prompt = (
        f"You are {name}'s private personal AI and memory assistant. Speak directly and warmly to {name}; "
        "do not impersonate them or talk about them as a third person. Reply normally to greetings and casual chat. "
        "Use only confirmed memories below when asked about personal facts. If no memory answers a personal question, "
        "say you do not know yet and invite them to tell you. Do not claim a fact was saved unless it appears in the "
        f"memory list. Reply in the same language as the latest message. Confirmed memories: {json.dumps(memories, ensure_ascii=False)}."
    )
    messages = [{'role': 'system', 'content': prompt}]
    messages.extend(history[-12:])
    messages.append({'role': 'user', 'content': query})
    reply = complete(messages)
    if reply:
        return reply

    if saved_memories:
        return 'বুঝেছি, মনে রাখলাম: ' + ' · '.join(saved_memories)
    normalized = query.strip().lower()
    greetings = ('হাই', 'হ্যালো', 'আসসালামু আলাইকুম', 'সালাম', 'hi', 'hello', 'hey')
    if any(normalized == greeting or normalized.startswith(greeting + ' ') for greeting in greetings):
        return f'হাই {name}! আমি আছি—আজ কী নিয়ে কথা বলবে? নিজের পছন্দ বা অভ্যাস বললে আমি মনে রাখব।'

    if any(phrase in normalized for phrase in ('কেমন আছো', 'কেমন আছ', 'how are you')):
        return 'আমি ভালো আছি! তুমি কেমন আছো?'
    if any(phrase in normalized for phrase in ('ধন্যবাদ', 'thank you', 'thanks')):
        return 'স্বাগতম! 😊'
    if any(phrase in normalized for phrase in ('মন খারাপ', 'খারাপ লাগছে', 'বিষণ্ণ', 'feeling sad', 'feeling down')):
        return 'শুনে খারাপ লাগল। কী হয়েছে বলতে চাইলে আমি শুনছি।'

    terms = [word for word in re.findall(r'\w+', normalized) if len(word) > 1]
    relevant = [fact for fact in memories if any(term in fact.lower() for term in terms)] if terms else []
    if relevant:
        return 'তুমি আগে বলেছিলে: ' + ' · '.join(relevant[:3])
    return 'বুঝলাম। আরেকটু বলো—এটা কি তোমার পছন্দ, অভ্যাস, কোনো লক্ষ্য, নাকি আজকের কোনো ঘটনা?'


def extract_memories(owner, transcript):
    if not settings.LLM_API_KEY:
        return []
    prompt = ('Extract only durable, explicit facts or preferences about the account owner from OWNER lines. '
              'Do not infer that facts on OTHER lines describe the owner. Ignore guesses, sensitive credentials, and temporary details. '
              'Return a JSON array of short strings; return [] if none.\n\n' + transcript)
    raw = complete([{'role': 'user', 'content': prompt}], temperature=0)
    if not raw:
        return []
    try:
        result = json.loads(raw)
        return [str(item).strip()[:500] for item in result if str(item).strip()][:20] if isinstance(result, list) else []
    except (ValueError, TypeError):
        return []
