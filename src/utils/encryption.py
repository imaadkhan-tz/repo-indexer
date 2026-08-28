"""
Token encryption utilities for securing GitHub tokens at rest.
"""
import logging
from typing import Optional

from cryptography.fernet import Fernet, InvalidToken

logger = logging.getLogger(__name__)


class TokenEncryption:
    """
    Handles encryption and decryption of sensitive tokens.
    Uses Fernet symmetric encryption (AES-128-CBC with HMAC).
    """
    
    _instance: Optional["TokenEncryption"] = None
    _fernet: Optional[Fernet] = None
    
    def __new__(cls):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance
    
    def initialize(self, encryption_key: Optional[str] = None) -> None:
        """
        Initialize the encryption with a key.
        
        Args:
            encryption_key: Base64-encoded Fernet key. If None, encryption is disabled.
        """
        if not encryption_key:
            raise ValueError("TOKEN_ENCRYPTION_KEY is required — refusing to start without encryption")
        try:
            self._fernet = Fernet(encryption_key.encode())
            logger.info("Token encryption initialized successfully")
        except Exception as e:
            raise ValueError(f"Invalid TOKEN_ENCRYPTION_KEY: {e}")
    
    @property
    def is_enabled(self) -> bool:
        """Check if encryption is enabled."""
        return self._fernet is not None
    
    def encrypt(self, plaintext: str) -> str:
        """
        Encrypt a string value.
        
        Args:
            plaintext: The value to encrypt
            
        Returns:
            Base64-encoded encrypted value, or original value if encryption disabled
        """
        if not plaintext:
            return plaintext
            
        if not self._fernet:
            raise RuntimeError("Cannot encrypt: TOKEN_ENCRYPTION_KEY not initialized")
        
        try:
            encrypted = self._fernet.encrypt(plaintext.encode())
            return encrypted.decode()  # Fernet output is already base64
        except Exception as e:
            logger.error(f"Encryption failed: {e}")
            raise ValueError("Failed to encrypt token")
    
    def decrypt(self, ciphertext: str) -> str:
        """
        Decrypt an encrypted value.
        
        Args:
            ciphertext: Base64-encoded encrypted value
            
        Returns:
            Decrypted plaintext value
        """
        if not ciphertext:
            return ciphertext
            
        if not self._fernet:
            raise RuntimeError("Cannot decrypt: TOKEN_ENCRYPTION_KEY not initialized")
        
        try:
            decrypted = self._fernet.decrypt(ciphertext.encode())
            return decrypted.decode()
        except InvalidToken:
            # Might be stored in plaintext before encryption was enabled
            logger.warning("Failed to decrypt token, returning as-is")
            return ciphertext
        except Exception as e:
            logger.error(f"Decryption failed: {e}")
            raise ValueError("Failed to decrypt token")


# Singleton instance
token_encryption = TokenEncryption()
