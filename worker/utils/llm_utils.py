from typing import Any, List, Dict, Type, Optional, TypeVar
from pydantic import BaseModel

T = TypeVar("T", bound=BaseModel)

async def call_llm_structured(
    llm_client: Any,
    model: str,
    messages: List[Dict[str, str]],
    pydantic_model: Type[T],
    logger,
    max_tokens: int = 1024,
    temperature: float = 0.0,
    retry: bool = True,
    backup_llm_client: Optional[Any] = None,
    backup_model: Optional[str] = None,
) -> Optional[T]:
    """
    Calls an LLM and returns a validated structured dictionary
    using a Pydantic model for schema validation.
    Automatically retries once if the first call fails, then uses the optional
    backup provider if one is configured.

    Parameters
    ----------
    llm_client : Any
        The LLM client instance (e.g., OpenAI, Qwen, Grok, etc.).
    model : str
        Model name (e.g., "gpt-4o-mini", "qwen-plus", "grok-4-non-reasoning").
    messages : List[Dict[str, str]]
        Chat messages in OpenAI format.
    pydantic_model : BaseModel subclass
        The Pydantic model used for structured validation of the LLM response.
    logger :
        Logger instance for diagnostics.
    max_tokens : int, optional
        Maximum tokens for the response. Default is 1024.
    temperature : float, optional
        Sampling temperature. Default is 0.0.
    retry : bool, optional
        Whether to retry each configured provider once. Default is True.
    backup_llm_client : Any, optional
        Secondary OpenAI-compatible client used after the primary fails.
    backup_model : str, optional
        Model exposed by the secondary provider.

    Returns
    -------
    T | None
        A validated Pydantic model if successful, otherwise None.
    """

    async def _attempt_request(client: Any, selected_model: str) -> T:
        """Encapsulates a single attempt to call the LLM."""
        llm_response = await client.chat.completions.parse(
            model=selected_model,
            messages=messages,
            response_format=pydantic_model,
            temperature=temperature,
            max_tokens=max_tokens,
        )
        
        raw_parsed = llm_response.choices[0].message.parsed
        
        return pydantic_model.model_validate(raw_parsed)

    providers = [("primary", llm_client, model)]
    if backup_llm_client is not None and backup_model:
        providers.append(("backup", backup_llm_client, backup_model))

    attempts_per_provider = 2 if retry else 1

    for provider_index, (provider_name, client, selected_model) in enumerate(providers):
        for attempt in range(1, attempts_per_provider + 1):
            try:
                return await _attempt_request(client, selected_model)
            except Exception as error:
                logger.warning(
                    f"{provider_name.capitalize()} LLM attempt "
                    f"{attempt}/{attempts_per_provider} failed: {error}"
                )

        if provider_index + 1 < len(providers):
            logger.warning("Primary LLM failed; switching to the backup LLM.")

    logger.error("All configured LLM providers failed.")
    return None
