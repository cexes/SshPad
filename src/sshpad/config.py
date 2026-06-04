from pydantic import BaseModel, Field
from typing import Optional


class SshEndpoint(BaseModel):
    host: str = ""
    port: int = 22
    username: str = ""
    key_path: Optional[str] = None
    password: Optional[str] = None


class JumpConfig(SshEndpoint):
    enabled: bool = False


class ServerProfile(BaseModel):
    name: str = ""
    target: SshEndpoint
    jump: JumpConfig = Field(default_factory=JumpConfig)
