# test_gemini.py
import google.generativeai as genai
import os
from dotenv import load_dotenv

load_dotenv()
API_KEY = os.getenv("GEMINI_API_KEY")

genai.configure(api_key=API_KEY) #type: ignore

# Probar modelo
model = genai.GenerativeModel("gemini-2.0-flash") # type: ignore

# Prompt simple
response = model.generate_content("Di 'hola' en JSON: {\"mensaje\": \"hola\"}")

print("Respuesta:", response.text)
