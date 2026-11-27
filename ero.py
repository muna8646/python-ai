import speech_recognition as sr
import subprocess
import base64
import requests
from bs4 import BeautifulSoup
from urllib.parse import quote
import time
import re
import json
import os
import difflib

# ==========================================
# ERO AI - CONFIGURATION
# ==========================================

print("Starting ERO AI...", flush=True)

HEADERS = {
    "User-Agent": "EROAssistant/1.0 (Python voice assistant)"
}

MEMORY_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "ero_memory.json")


def load_memory():
    """Load ERO's persistent remembered facts and answer cache."""
    if not os.path.exists(MEMORY_FILE):
        return {"facts": {}, "answers": {}}

    try:
        with open(MEMORY_FILE, "r", encoding="utf-8") as memory_file:
            memory = json.load(memory_file)

        if not isinstance(memory, dict):
            return {"facts": {}, "answers": {}}

        memory.setdefault("facts", {})
        memory.setdefault("answers", {})
        memory.setdefault("history", [])

        if not isinstance(memory["facts"], dict):
            memory["facts"] = {}
        if not isinstance(memory["answers"], dict):
            memory["answers"] = {}
        if not isinstance(memory["history"], list):
            memory["history"] = []

        return memory

    except (OSError, json.JSONDecodeError):
        return {"facts": {}, "answers": {}}


def save_memory(memory):
    """Save knowledge locally without exposing it during normal conversation."""
    try:
        with open(MEMORY_FILE, "w", encoding="utf-8") as memory_file:
            json.dump(memory, memory_file, ensure_ascii=False, indent=2)
    except OSError as error:
        print("ERO memory error:", error)


memory = load_memory()


def normalize(text):
    return re.sub(r"[^a-z0-9 ]", "", text.lower()).strip()


# ==========================================
# WINDOWS VOICE SYSTEM
# ==========================================

def speak(text):
    """Print and speak every ERO response."""

    text = str(text).strip()

    if not text:
        return

    print(f"\nERO: {text}", flush=True)

    try:
        encoded_text = base64.b64encode(
            text.encode("utf-8")
        ).decode("ascii")

        powershell_script = (
            "Add-Type -AssemblyName System.Speech; "
            f"$text = [System.Text.Encoding]::UTF8.GetString("
            f"[System.Convert]::FromBase64String('{encoded_text}')); "
            "$voice = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
            "$voice.Volume = 100; "
            "$voice.Rate = 0; "
            "$voice.Speak($text); "
            "$voice.Dispose()"
        )

        subprocess.run(
            [
                "powershell.exe",
                "-NoProfile",
                "-NonInteractive",
                "-Command",
                powershell_script
            ],
            check=True,
            timeout=60
        )

    except subprocess.TimeoutExpired:
        print("ERO speech error: Speaking took too long.")

    except Exception as error:
        print("ERO speech error:", error)


# ==========================================
# MICROPHONE AND SPEECH RECOGNITION
# ==========================================

recognizer = sr.Recognizer()
recognizer.dynamic_energy_threshold = True
recognizer.pause_threshold = 0.8


def listen():

    try:
        with sr.Microphone() as source:

            print("\nERO is listening...", flush=True)

            recognizer.adjust_for_ambient_noise(
                source,
                duration=0.4
            )

            audio = recognizer.listen(
                source,
                timeout=8,
                phrase_time_limit=12
            )

        try:
            question = recognizer.recognize_google(audio)

            print("You:", question, flush=True)

            return question.lower().strip()

        except sr.UnknownValueError:
            speak(
                "Sorry, I did not understand. "
                "Please say that again."
            )
            return None

        except sr.RequestError:
            speak(
                "My speech recognition service is unavailable. "
                "Please check your internet connection."
            )
            return None

    except sr.WaitTimeoutError:
        return None

    except OSError:
        speak(
            "I cannot access your microphone. "
            "Please check your microphone settings."
        )
        return None


# ==========================================
# WIKIPEDIA SEARCH BACKUP
# ==========================================

def wikipedia_search(question):

    search_url = "https://en.wikipedia.org/w/api.php"

    search_params = {
        "action": "query",
        "list": "search",
        "srsearch": question,
        "format": "json"
    }

    response = requests.get(
        search_url,
        params=search_params,
        headers=HEADERS,
        timeout=8
    )

    response.raise_for_status()

    data = response.json()

    results = data.get("query", {}).get("search", [])

    if not results:
        return None

    page_id = results[0]["pageid"]

    extract_params = {
        "action": "query",
        "pageids": page_id,
        "prop": "extracts",
        "exintro": True,
        "explaintext": True,
        "format": "json"
    }

    extract_response = requests.get(
        search_url,
        params=extract_params,
        headers=HEADERS,
        timeout=8
    )

    extract_response.raise_for_status()

    extract_data = extract_response.json()

    page = extract_data["query"]["pages"][str(page_id)]

    answer = page.get("extract", "")

    return answer if answer else None


# ==========================================
# DUCKDUCKGO SEARCH
# ==========================================

def duckduckgo_search(question):

    url = "https://html.duckduckgo.com/html/?q=" + quote(question)

    response = requests.get(
        url,
        headers=HEADERS,
        timeout=5
    )

    response.raise_for_status()

    soup = BeautifulSoup(response.text, "html.parser")

    results = []

    for item in soup.select(".result")[:3]:

        snippet = item.select_one(".result__snippet")

        if snippet:
            text = snippet.get_text(" ", strip=True)

            if text:
                results.append(text)

    return results


def find_cached_answer(question):
    """Retrieve an exact or closely matching previously learned answer."""
    key = normalize(question)

    if key in memory["answers"]:
        return memory["answers"][key]

    keys = list(memory["answers"])
    match = difflib.get_close_matches(key, keys, n=1, cutoff=0.82)

    if match:
        return memory["answers"][match[0]]

    return None


def make_concise_answer(answer):
    """Reduce answers to one or two clear spoken paragraphs."""
    answer = re.sub(r"\s+", " ", str(answer)).strip()

    sentences = re.split(r"(?<=[.!?])\s+", answer)
    result = " ".join(sentences[:2]).strip()

    if len(result) > 600:
        result = result[:597].rsplit(" ", 1)[0] + "..."

    return result


def search_internet(question):
    """Silently search, cache the result, and return a concise answer."""
    cached = find_cached_answer(question)
    if cached:
        return cached

    try:
        results = duckduckgo_search(question)
        if results:
            answer = make_concise_answer(" ".join(results))
            memory["answers"][normalize(question)] = answer
            save_memory(memory)
            return answer

    except Exception:
        pass

    try:
        answer = wikipedia_search(question)
        if answer:
            answer = make_concise_answer(answer)
            memory["answers"][normalize(question)] = answer
            save_memory(memory)
            return answer

    except Exception:
        pass

    return None


# ==========================================
# ERO BRAIN - INTELLIGENT CONVERSATION
# ==========================================

def answer_question(question):
    if not question:
        return None

    question = re.sub(r"\s+", " ", question.strip())
    normalized_question = normalize(question)

    if any(word in normalized_question for word in (
        "goodbye", "exit", "quit", "shut down", "stop listening"
    )):
        remember_conversation(question, "Goodbye!")
        speak("Goodbye!")
        return "exit"

    learned = extract_learned_fact(question)
    if learned:
        key, fact, confirmation = learned
        memory["facts"][key] = fact
        save_memory(memory)
        remember_conversation(question, confirmation)
        speak(confirmation)
        return None

    question_key = normalize(question)

    for subject, fact in memory["facts"].items():
        if subject and subject in question_key:
            remember_conversation(question, fact)
            speak(fact)
            return None

    local_answer = ask_local_ai(question)
    if local_answer:
        remember_conversation(question, local_answer)
        speak(local_answer)
        return None

    cached = find_cached_answer(question)
    if cached:
        remember_conversation(question, cached)
        speak(cached)
        return None

    answer = (
        "I do not have enough reliable information to answer that yet. "
        "You can teach me by saying: remember that something is something."
    )
    remember_conversation(question, answer)
    speak(answer)
    return None


# ==========================================
# LOCAL CONVERSATIONAL AI
# ==========================================

OLLAMA_URL = os.getenv("ERO_OLLAMA_URL", "http://localhost:11434/api/chat")
OLLAMA_MODEL = os.getenv("ERO_OLLAMA_MODEL", "qwen2.5:3b")


def ask_local_ai(question):
    """Ask an installed Ollama model for a natural, concise answer."""
    try:
        system_prompt = (
            "You are ERO, a helpful, intelligent, and friendly voice assistant. "
            "Answer the user's latest request directly and naturally. Give only a brief "
            "answer plus a short explanation when useful. Avoid saying that you searched "
            "the internet. Do not be overly formal or repeat the question. "
            "Use clear language that sounds natural when spoken aloud."
        )

        remembered_facts = list(memory["facts"].values())[-12:]
        if remembered_facts:
            system_prompt += "\nKnown facts: " + " | ".join(remembered_facts)

        recent_history = memory["history"][-8:]
        messages = [{"role": "system", "content": system_prompt}]

        for turn in recent_history:
            role = turn.get("role")
            content = turn.get("content")
            if role in ("user", "assistant") and content:
                messages.append({"role": role, "content": content})

        messages.append({"role": "user", "content": question})

        response = requests.post(
            OLLAMA_URL,
            json={
                "model": OLLAMA_MODEL,
                "messages": messages,
                "stream": False,
                "options": {"temperature": 0.7, "num_predict": 220}
            },
            timeout=20
        )
        response.raise_for_status()
        answer = response.json().get("message", {}).get("content", "").strip()

        if answer:
            return re.sub(r"\s+", " ", answer).strip()

    except requests.RequestException:
        pass

    return None


def remember_conversation(question, answer):
    """Store only useful conversation turns and a bounded answer cache."""
    memory["history"].append({"role": "user", "content": question[:500]})
    memory["history"].append({"role": "assistant", "content": answer[:500]})
    memory["history"] = memory["history"][-20:]

    key = normalize(question)
    if key and len(answer) <= 1000:
        memory["answers"][key] = answer

    save_memory(memory)


def extract_learned_fact(text):
    """Learn explicit personal facts written or spoken naturally."""
    patterns = [
        r"(?:remember|learn)\s+(?:that\s+)?(.+)",
        r"(?:my name is|call me)\s+(.+)",
        r"(?:i am|i'm)\s+(.+)",
        r"(?:i live in|i work at|i work for)\s+(.+)"
    ]

    for pattern in patterns:
        match = re.search(pattern, text, re.IGNORECASE)
        if match:
            fact = match.group(1).strip(" .")
            if len(fact) >= 2:
                if re.search(r"^(?:my name is|call me)\b", text, re.IGNORECASE):
                    name = fact
                    return "name", name, f"I will remember that your name is {name}."
                if re.search(r"^i am\b|^i'm\b", text, re.IGNORECASE):
                    return "personal", fact, f"I will remember that you are {fact}."
                if re.search(r"^i live in\b", text, re.IGNORECASE):
                    return "location", fact, f"I will remember that you live in {fact}."
                if re.search(r"^i work (?:at|for)\b", text, re.IGNORECASE):
                    return "work", fact, f"I will remember that you work {fact}."

                if " is " in fact:
                    subject = fact.split(" is ", 1)[0].strip()
                    return normalize(subject), fact, "I have learned that and will remember it."

                return normalize(fact), fact, "I have learned that and will remember it."

    return None


# ==========================================
# MAIN PROGRAM
# ==========================================

def main():

    speak("Hello. I am ERO, your personal AI assistant.")

    speak("Ask me a question.")

    while True:

        try:

            question = listen()

            if question:

                result = answer_question(question)

                if result == "exit":
                    break

        except KeyboardInterrupt:

            speak("ERO is shutting down. Goodbye!")

            break

        except Exception as error:

            print("Unexpected error:", error)


if __name__ == "__main__":
    main()
