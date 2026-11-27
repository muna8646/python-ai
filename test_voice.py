import pyttsx3

print("Starting voice test...")

engine = pyttsx3.init("sapi5")
engine.setProperty("volume", 1.0)
engine.setProperty("rate", 150)

engine.say("Hello! I am ERO. I can now speak to you.")
engine.runAndWait()

print("Voice test completed.")