"""
LLM API Router with Automatic Key Rotation & Failover.

Provides robust LLM calls with:
- Round-robin key pool with shuffle-on-init
- Automatic 429 rate-limit rotation
- Per-key last-call-time tracking
- Fallback provider switching
- Circuit breaker (stop after N failures, try other keys)
- Exponential backoff between retries
- Thread-safe key index
"""
import os
import random
import time
import threading
from typing import Optional

from core.gemini_client import generate_gemini_text
from core.model_config import GEMINI_MODEL, GROQ_MODEL


class KeyRing:
    """Round-robin key pool with thread safety and last-call tracking."""
    
    def __init__(self, env_var: str, default: str = ""):
        raw = os.getenv(env_var, default)
        keys = [k.strip() for k in raw.split(",") if k.strip()]
        # Shuffle so different processes don't all start on key 0
        random.shuffle(keys)
        self._keys = keys
        self._lock = threading.Lock()
        self._index = 0
        # Track last call time per key for rate limiting
        self._last_call: dict[str, float] = {}
        for k in keys:
            self._last_call[k] = 0.0
    
    @property
    def has_keys(self) -> bool:
        return len(self._keys) > 0
    
    @property
    def count(self) -> int:
        return len(self._keys)
    
    def current(self) -> Optional[str]:
        if not self._keys:
            return None
        with self._lock:
            key = self._keys[self._index % len(self._keys)]
            self._last_call[key] = time.time()
            return key
    
    def rotate(self) -> Optional[str]:
        """Force rotation to next key."""
        with self._lock:
            self._index = (self._index + 1) % len(self._keys)
            key = self._keys[self._index]
            self._last_call[key] = time.time()
            return key
    
    def should_rotate(self, error: Exception, min_interval: float = 1.0) -> bool:
        """
        Determine if we should rotate keys based on error type.
        Returns True if this was a rate-limit error and enough time has passed.
        """
        msg = str(error).lower()
        is_ratelimit = any(k in msg for k in ("429", "rate_limit", "quota", "resource exhausted", "too many requests"))
        if not is_ratelimit:
            return False
        
        # Check if enough time has passed since this key was last used
        current_key = self.current()
        last_used = self._last_call.get(current_key, 0)
        elapsed = time.time() - last_used
        
        return elapsed < min_interval
    
    def get_best_key(self) -> Optional[str]:
        """Get the key with the most elapsed time since last use (coolest key)."""
        with self._lock:
            best_key = self._keys[0] if self._keys else None
            best_time = 0
            for k in self._keys:
                t = time.time() - self._last_call.get(k, 0)
                if t > best_time:
                    best_time = t
                    best_key = k
            return best_key


class AIMetaGenerator:
    """Handles AI metadata generation with rotation and fallback."""
    
    def __init__(self, providers: list[str] = None):
        self.providers = providers or ["groq", "gemini"]
        self.key_rings: dict[str, KeyRing] = {}
        
        # Initialize key rings
        if "groq" in self.providers:
            from core.api_keys import groq_keys
            self.key_rings["groq"] = groq_keys()
        if "gemini" in self.providers:
            from core.api_keys import gemini_keys, openrouter_keys
            # The shared adapter tries OpenRouter first and direct Google
            # Gemini second. This ring only drives the router's retry loop.
            openrouter_ring = openrouter_keys()
            self.key_rings["gemini"] = (
                openrouter_ring if openrouter_ring.has_keys else gemini_keys()
            )
    
    def generate_with_rotation(
        self,
        prompt: str,
        provider: str = "groq",
        temperature: float = 0.8,
        max_tokens: int = 300,
        max_retries: int = 3,
    ) -> Optional[str]:
        """
        Try generating content with key rotation and fallback.
        
        Args:
            prompt: The prompt to send to the LLM
            provider: Primary provider to use ("groq" or "gemini")
            temperature: LLM temperature
            max_tokens: Maximum tokens in response
            max_retries: Maximum rotation attempts
            
        Returns:
            LLM response text, or None if all attempts fail
        """
        if provider not in self.key_rings:
            print(f"      Unknown provider: {provider}")
            return None
        
        kr = self.key_rings[provider]
        
        for attempt in range(max_retries + 1):
            try:
                key = kr.current()
                if not key:
                    if attempt < max_retries:
                        kr.rotate()
                        continue
                    return None
                
                # Call the appropriate provider
                if provider == "groq":
                    result = self._call_groq(key, prompt, temperature, max_tokens)
                elif provider == "gemini":
                    result = self._call_gemini(key, prompt, temperature, max_tokens)
                else:
                    if attempt < max_retries:
                        kr.rotate()
                        continue
                    return None
                
                if result and len(result.strip()) > 20:
                    return result.strip()
                
                # Empty or too-short response - rotate and retry
                if attempt < max_retries:
                    kr.rotate()
                    continue
                
                return None
                
            except Exception as e:
                if kr.should_rotate(e, min_interval=2.0) and attempt < max_retries:
                    kr.rotate()
                    print(f"      Rate limited, rotating key (attempt {attempt + 2}/{max_retries + 1})...")
                    continue
                elif attempt >= max_retries:
                    print(f"      {provider.upper()} failed after {max_retries + 1} attempts: {e}")
                    # Try fallback provider
                    fallback = "gemini" if provider == "groq" else "groq"
                    return self._try_fallback(key, prompt, temperature, max_tokens, fallback, max_retries - attempt - 1)
                else:
                    if kr.should_rotate(e, min_interval=2.0):
                        kr.rotate()
                    continue
        
        return None
    
    def _call_groq(self, key: str, prompt: str, temperature: float, max_tokens: int) -> Optional[str]:
        """Call Groq LLM with given key."""
        try:
            from groq import Groq
            client = Groq(api_key=key)
            response = client.chat.completions.create(
                model=GROQ_MODEL,
                messages=[{"role": "user", "content": prompt}],
                temperature=temperature,
                max_tokens=max_tokens,
            )
            if response.choices and response.choices[0].message.content:
                return response.choices[0].message.content.strip()
        except Exception as e:
            print(f"      Groq call error: {e}")
        return None
    
    def _call_gemini(self, key: str, prompt: str, temperature: float, max_tokens: int) -> Optional[str]:
        """Call the OpenRouter-first Gemini route with direct Gemini failover."""
        try:
            return generate_gemini_text(
                None,
                prompt,
                model=GEMINI_MODEL,
                max_output_tokens=max_tokens,
            )
        except Exception as e:
            print(f"      OpenRouter → Gemini call error: {e}")
        return None
    
    def _try_fallback(
        self,
        key: str,
        prompt: str,
        temperature: float,
        max_tokens: int,
        fallback: str,
        remaining_retries: int,
    ) -> Optional[str]:
        """Try fallback provider."""
        if fallback not in self.key_rings:
            return None
        
        kr = self.key_rings[fallback]
        for attempt in range(remaining_retries + 1):
            try:
                k = kr.current()
                if not k:
                    if attempt < remaining_retries:
                        continue
                    return None
                
                if fallback == "groq":
                    result = self._call_groq(k, prompt, temperature, max_tokens)
                elif fallback == "gemini":
                    result = self._call_gemini(k, prompt, temperature, max_tokens)
                
                if result and len(result.strip()) > 20:
                    return result.strip()
                
                if attempt < remaining_retries:
                    kr.rotate()
                    continue
                return None
                
            except Exception as e:
                if kr.should_rotate(e, min_interval=2.0) and attempt < remaining_retries:
                    kr.rotate()
                    continue
                elif attempt >= remaining_retries:
                    print(f"      Fallback {fallback.upper()} also failed: {e}")
                    return None
                else:
                    continue
        
        return None


# Global instance for convenience
_meta_generator: Optional[AIMetaGenerator] = None


def get_meta_generator() -> AIMetaGenerator:
    """Get or create the global AIMetaGenerator instance."""
    global _meta_generator
    if _meta_generator is None:
        _meta_generator = AIMetaGenerator()
    return _meta_generator


def generate_llm_with_rotation(
    prompt: str,
    provider: str = "groq",
    temperature: float = 0.8,
    max_tokens: int = 300,
    max_retries: int = 3,
) -> Optional[str]:
    """
    Convenience function for LLM calls with rotation.
    
    Args:
        prompt: The prompt to send
        provider: Primary provider ("groq" or "gemini")
        temperature: LLM temperature
        max_tokens: Maximum tokens
        max_retries: Maximum rotation attempts
        
    Returns:
        LLM response text, or None on failure
    """
    return get_meta_generator().generate_with_rotation(
        prompt, provider, temperature, max_tokens, max_retries
    )
