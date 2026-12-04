import asyncio
import edge_tts
from pathlib import Path
from config import NICHES

async def generate_voice_async(text, voice, rate, output_path, pitch="+0Hz"):
    """Asynchronously generates speech using edge-tts."""
    communicate = edge_tts.Communicate(text, voice, rate=rate, pitch=pitch)
    await communicate.save(output_path)

def generate_voice(niche_key, text, video_dir, output_filename=None, voice_settings=None):
    """Synchronous wrapper to generate voiceover audio using edge-tts.

    voice_settings: optional {"voice", "rate", "pitch"} overriding the niche defaults (A/B experiments).
    """
    if niche_key not in NICHES:
        raise ValueError(f"Niche '{niche_key}' is not configured.")

    niche = {**NICHES[niche_key], **(voice_settings or {})}
    voice = niche["voice"]
    rate = niche["rate"]
    pitch = niche.get("pitch", "+0Hz")
    
    if not output_filename:
        output_filename = f"{niche_key}_voiceover.mp3"
        
    output_path = video_dir / output_filename
    
    print(f"Generating voiceover using edge-tts voice '{voice}' (rate: {rate}, pitch: {pitch})...")
    
    try:
        # Run the async function synchronously
        asyncio.run(generate_voice_async(text, voice, rate, str(output_path), pitch=pitch))
        print(f"Voiceover saved to: {output_path}")
        return output_path
    except Exception as e:
        print(f"Failed to generate voiceover: {e}")
        raise e
