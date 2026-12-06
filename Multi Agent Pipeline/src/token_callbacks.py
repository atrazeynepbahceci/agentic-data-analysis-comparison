from langchain_core.callbacks.base import BaseCallbackHandler
from langchain_core.outputs import LLMResult, ChatGeneration
from typing import Any, Dict, List


class TokenUsageCallbackHandler(BaseCallbackHandler):
    """
    Tracks token usage across ALL LLM calls in an agent workflow
    """
    def __init__(self):
        super().__init__()
        self.llm_calls = 0
        self.call_details = []
        
        self.total_prompt_tokens = 0
        self.total_completion_tokens = 0
        self.total_tokens_used = 0
    
    def on_llm_start(self, *args, **kwargs):
        self.llm_calls += 1
    
    def on_llm_end(self, response: LLMResult, **kwargs: Any) -> None:
        usage_extracted = False
        
        # Method 1: Check llm_output
        if hasattr(response, 'llm_output') and response.llm_output:
            if 'token_usage' in response.llm_output:
                token_usage = response.llm_output['token_usage']
                prompt_tokens = token_usage.get('prompt_tokens', 0)
                completion_tokens = token_usage.get('completion_tokens', 0)
                total_tokens = token_usage.get('total_tokens', 0)
                
                self.total_prompt_tokens += prompt_tokens
                self.total_completion_tokens += completion_tokens
                self.total_tokens_used += total_tokens
                
                self.call_details.append({
                    'call_number': self.llm_calls,
                    'prompt_tokens': prompt_tokens,
                    'completion_tokens': completion_tokens,
                    'total_tokens': total_tokens
                })
                usage_extracted = True
        
        # Method 2: Check usage_metadata in message
        if not usage_extracted and response.generations and response.generations[0]:
            first_generation = response.generations[0][0]
            
            if isinstance(first_generation, ChatGeneration) and hasattr(first_generation.message, 'usage_metadata'):
                usage_metadata = first_generation.message.usage_metadata
                
                if usage_metadata:
                    prompt_tokens = usage_metadata.get('input_tokens', 0)
                    completion_tokens = usage_metadata.get('output_tokens', 0)
                    total_tokens = usage_metadata.get('total_tokens', prompt_tokens + completion_tokens)
                    
                    self.total_prompt_tokens += prompt_tokens
                    self.total_completion_tokens += completion_tokens
                    self.total_tokens_used += total_tokens
                    
                    self.call_details.append({
                        'call_number': self.llm_calls,
                        'prompt_tokens': prompt_tokens,
                        'completion_tokens': completion_tokens,
                        'total_tokens': total_tokens
                    })
                    usage_extracted = True
        
        # Method 3: Check response_metadata (Gemini specific)
        if not usage_extracted and response.generations and response.generations[0]:
            first_generation = response.generations[0][0]
            
            if hasattr(first_generation, 'message') and hasattr(first_generation.message, 'response_metadata'):
                response_metadata = first_generation.message.response_metadata
                if 'usage_metadata' in response_metadata:
                    usage_metadata = response_metadata['usage_metadata']
                    prompt_tokens = usage_metadata.get('prompt_token_count', 0)
                    completion_tokens = usage_metadata.get('candidates_token_count', 0)
                    total_tokens = usage_metadata.get('total_token_count', prompt_tokens + completion_tokens)
                    
                    self.total_prompt_tokens += prompt_tokens
                    self.total_completion_tokens += completion_tokens
                    self.total_tokens_used += total_tokens
                    
                    self.call_details.append({
                        'call_number': self.llm_calls,
                        'prompt_tokens': prompt_tokens,
                        'completion_tokens': completion_tokens,
                        'total_tokens': total_tokens
                    })
                    usage_extracted = True
    
    def get_total_usage(self) -> Dict[str, Any]:
        return {
            "total_llm_calls": self.llm_calls,
            "total_prompt_tokens": self.total_prompt_tokens,
            "total_completion_tokens": self.total_completion_tokens,
            "total_tokens_used": self.total_tokens_used,
            "call_details": self.call_details
        }
    
    def reset(self):
        self.llm_calls = 0
        self.call_details = []
        self.total_prompt_tokens = 0
        self.total_completion_tokens = 0
        self.total_tokens_used = 0
