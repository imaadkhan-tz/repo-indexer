"""
Token encryption utilities for securing GitHub tokens at rest.
"""
import base64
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
        if encryption_key:
            try:
                self._fernet = Fernet(encryption_key.encode())
                logger.info("Token encryption initialized successfully")
            except Exception as e:
                logger.warning(f"Failed to initialize encryption: {e}. Tokens will not be encrypted.")
                self._fernet = None
        else:
            logger.warning("No encryption key provided. Tokens will not be encrypted.")
            self._fernet = None
    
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
            logger.warning("Encryption not initialized, storing token in plaintext")
            return plaintext
        
        try:
            encrypted = self._fernet.encrypt(plaintext.encode())
            return base64.urlsafe_b64encode(encrypted).decode()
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
            # Assume it was stored in plaintext
            return ciphertext
        
        try:
            encrypted = base64.urlsafe_b64decode(ciphertext.encode())
            decrypted = self._fernet.decrypt(encrypted)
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
