"""Command-line interface for TinyLM text generation (BPE-512 default, Char-94 compatible)."""

from __future__ import annotations

import argparse
from pathlib import Path
import sys
from typing import Sequence

from generation.engine import DEFAULT_MAX_ALLOWED_TOKENS, GenerationConfig, TinyLMInference
from generation.loader import DEFAULT_CHECKPOINT_PATH, DEFAULT_VOCAB_PATH


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Generate text with trained TinyLM on CPU.")
    parser.add_argument(
        "--prompt",
        type=str,
        default=None,
        help="Input prompt text. Omit to use --interactive mode.",
    )
    parser.add_argument(
        "--checkpoint",
        type=Path,
        default=DEFAULT_CHECKPOINT_PATH,
        help=f"Path to trained TinyLM checkpoint (default: {DEFAULT_CHECKPOINT_PATH}).",
    )
    parser.add_argument(
        "--vocab-path",
        type=Path,
        default=DEFAULT_VOCAB_PATH,
        help=f"Path to tokenizer vocab JSON (default: {DEFAULT_VOCAB_PATH}).",
    )
    parser.add_argument(
        "--merges-path",
        type=Path,
        default=None,
        help="Optional path to BPE merges file (auto-detected near vocab JSON when omitted).",
    )
    parser.add_argument(
        "--tokenizer-type",
        choices=("auto", "bpe", "character"),
        default="auto",
        help="Tokenizer type ('auto' inspects vocab metadata; default: auto).",
    )
    parser.add_argument(
        "--max-new-tokens",
        type=int,
        default=200,
        help="Maximum number of tokens to generate (default: 200).",
    )
    parser.add_argument(
        "--max-allowed-tokens",
        type=int,
        default=DEFAULT_MAX_ALLOWED_TOKENS,
        help=f"Safety upper bound for max-new-tokens (default: {DEFAULT_MAX_ALLOWED_TOKENS}).",
    )
    parser.add_argument(
        "--temperature",
        type=float,
        default=0.8,
        help="Sampling temperature > 0 (default: 0.8).",
    )
    parser.add_argument(
        "--top-k",
        type=int,
        default=40,
        help="Top-K cutoff (default: 40).",
    )
    parser.add_argument(
        "--no-top-k",
        action="store_true",
        help="Disable Top-K filtering.",
    )
    parser.add_argument(
        "--top-p",
        type=float,
        default=0.9,
        help="Top-P nucleus threshold in (0.0, 1.0] (default: 0.9).",
    )
    parser.add_argument(
        "--greedy",
        action="store_true",
        help="Use deterministic greedy argmax decoding instead of sampling.",
    )
    parser.add_argument(
        "--seed",
        type=int,
        default=42,
        help="Random seed for reproducible sampling (default: 42).",
    )
    parser.add_argument(
        "--interactive",
        action="store_true",
        help="Start an interactive prompt loop.",
    )
    return parser


def _format_telemetry(result) -> str:
    return (
        f"[tokenizer={result.tokenizer_type}, step={result.checkpoint_step}, "
        f"prompt_tokens={result.prompt_token_count}, truncated={result.context_truncated}, "
        f"unk={result.unk_token_count}, tokens={result.num_generated_tokens}, "
        f"eos={result.stopped_on_eos}, time={result.elapsed_sec}s, speed={result.tokens_per_sec} tok/s]"
    )


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_arg_parser()
    args = parser.parse_args(argv)

    try:
        config = GenerationConfig(
            max_new_tokens=args.max_new_tokens,
            temperature=args.temperature,
            top_k=None if args.no_top_k else args.top_k,
            top_p=args.top_p,
            greedy=args.greedy,
            seed=args.seed,
            device="cpu",
        )
        config.validate(max_allowed_tokens=args.max_allowed_tokens)

        engine = TinyLMInference(
            checkpoint_path=args.checkpoint,
            vocab_path=args.vocab_path,
            merges_path=args.merges_path,
            tokenizer_type=args.tokenizer_type,
            device="cpu",
            max_allowed_tokens=args.max_allowed_tokens,
        )
    except (FileNotFoundError, ValueError, TypeError, RuntimeError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    try:
        with engine:
            if args.interactive or args.prompt is None:
                print("TinyLM Interactive Generation (type 'quit' or 'exit' to stop)")
                while True:
                    try:
                        user_prompt = input("\nPrompt> ")
                    except EOFError:
                        break
                    if user_prompt.strip().lower() in {"quit", "exit"}:
                        break
                    if not user_prompt.strip():
                        print("Please enter a non-empty prompt.")
                        continue
                    try:
                        result = engine.generate(user_prompt, config=config)
                    except (ValueError, TypeError, RuntimeError) as exc:
                        print(f"Generation error: {exc}", file=sys.stderr)
                        continue
                    print(f"\n{result.full_text}")
                    print(_format_telemetry(result))
            else:
                result = engine.generate(args.prompt, config=config)
                print(result.full_text)
                print(f"\n{_format_telemetry(result)}")
    except (FileNotFoundError, ValueError, TypeError, RuntimeError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
