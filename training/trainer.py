"""CPU-safe training and validation loop for TinyLM (Phase 6)."""

from __future__ import annotations

import ctypes
import json
import math
from pathlib import Path
import sys
import time
from typing import Any

import torch
import torch.nn as nn

from model.tinylm import TinyLM
from training.checkpoint import load_checkpoint, save_checkpoint
from training.config import TrainingConfig
from training.dataset import NextTokenDataset


MIN_SAFE_AVAIL_RAM_GB = 0.25


def get_available_ram_gb() -> float | None:
    """Return available physical system RAM in GiB on Windows, or None elsewhere."""
    if sys.platform != "win32":
        return None

    class MEMORYSTATUSEX(ctypes.Structure):
        _fields_ = [
            ("dwLength", ctypes.c_ulong),
            ("dwMemoryLoad", ctypes.c_ulong),
            ("ullTotalPhys", ctypes.c_ulonglong),
            ("ullAvailPhys", ctypes.c_ulonglong),
            ("ullTotalPageFile", ctypes.c_ulonglong),
            ("ullAvailPageFile", ctypes.c_ulonglong),
            ("ullTotalVirtual", ctypes.c_ulonglong),
            ("ullAvailVirtual", ctypes.c_ulonglong),
            ("sullAvailExtendedVirtual", ctypes.c_ulonglong),
        ]

    stat = MEMORYSTATUSEX()
    stat.dwLength = ctypes.sizeof(stat)
    if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat)):
        return None
    return round(stat.ullAvailPhys / (1024**3), 3)


class Trainer:
    """Manages reproducible CPU training, validation, logging, and checkpointing."""

    def __init__(
        self,
        model: TinyLM,
        train_dataset: NextTokenDataset,
        val_dataset: NextTokenDataset,
        training_config: TrainingConfig,
        checkpoint_dir: str | Path | None = None,
        log_path: str | Path | None = None,
    ) -> None:
        training_config.validate()
        if train_dataset.source_path.resolve() == val_dataset.source_path.resolve():
            raise ValueError("Training and validation datasets must not point to the same file.")

        self.model = model.to("cpu")
        self.train_dataset = train_dataset
        self.val_dataset = val_dataset
        self.config = training_config

        self.checkpoint_dir = Path(checkpoint_dir or training_config.checkpoint_dir)
        self.log_path = Path(log_path or (Path(training_config.log_dir) / "training_log.jsonl"))

        self.criterion = nn.CrossEntropyLoss()
        self.optimizer = torch.optim.AdamW(
            self.model.parameters(),
            lr=float(training_config.learning_rate),
            weight_decay=float(training_config.weight_decay),
        )

        self.rng = torch.Generator(device="cpu")
        self.rng.manual_seed(training_config.seed)

        self.current_step: int = 0
        self.best_val_loss: float = math.inf
        self.evals_without_improvement: int = 0
        self.history: list[dict[str, Any]] = []

    def train_step(self) -> tuple[float, float]:
        """Run one forward, loss, backward, gradient clip, and optimizer step."""
        self.model.train()
        x, y = self.train_dataset.sample_batch(self.config.batch_size, self.rng)

        self.optimizer.zero_grad(set_to_none=True)
        logits = self.model(x)
        loss = self.criterion(logits.view(-1, logits.size(-1)), y.view(-1))
        if not torch.isfinite(loss):
            raise FloatingPointError(f"Encountered non-finite training loss: {loss.item()}")

        loss.backward()
        grad_norm = torch.nn.utils.clip_grad_norm_(
            self.model.parameters(),
            max_norm=float(self.config.gradient_clip),
        )
        if not math.isfinite(float(grad_norm)):
            raise FloatingPointError(f"Encountered non-finite gradient norm: {float(grad_norm)}")
        self.optimizer.step()
        return float(loss.item()), float(grad_norm)

    def evaluate(self, num_batches: int | None = None) -> float:
        """Evaluate mean validation cross-entropy loss with gradients disabled."""
        batches_to_eval = num_batches or self.config.eval_batches
        self.model.eval()
        total_loss = 0.0
        count = 0

        with torch.no_grad():
            for x, y in self.val_dataset.iter_eval_batches(
                batch_size=self.config.batch_size,
                num_batches=batches_to_eval,
                seed=self.config.seed,
            ):
                logits = self.model(x)
                loss = self.criterion(logits.view(-1, logits.size(-1)), y.view(-1))
                total_loss += float(loss.item())
                count += 1

        self.model.train()
        return total_loss / count

    def _append_log(self, entry: dict[str, Any]) -> None:
        self.history.append(entry)
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        with self.log_path.open("a", encoding="utf-8", newline="\n") as handle:
            handle.write(json.dumps(entry) + "\n")

    def resume_from(self, checkpoint_path: str | Path) -> dict[str, Any]:
        """Restore model, optimizer, step, and best validation loss from a checkpoint."""
        payload = load_checkpoint(checkpoint_path, self.model, self.optimizer)
        self.current_step = int(payload["step"])
        self.best_val_loss = float(payload["best_val_loss"])
        return payload

    def train(
        self,
        max_steps: int | None = None,
        resume_from: str | Path | None = None,
    ) -> dict[str, Any]:
        """Run the training loop up to `max_steps` total steps."""
        if resume_from is not None:
            self.resume_from(resume_from)

        target_steps = max_steps if max_steps is not None else self.config.max_steps
        if target_steps <= 0:
            raise ValueError(f"max_steps must be positive, got {target_steps}.")

        start_time = time.perf_counter()
        last_train_loss: float | None = None
        last_val_loss: float | None = None

        while self.current_step < target_steps:
            self.current_step += 1
            train_loss, grad_norm = self.train_step()
            last_train_loss = train_loss
            elapsed = round(time.perf_counter() - start_time, 3)

            should_eval = (
                self.current_step % self.config.eval_interval == 0
                or self.current_step == target_steps
            )
            should_log = (
                self.current_step % self.config.log_interval == 0
                or should_eval
                or self.current_step == 1
            )

            val_loss: float | None = None
            if should_eval:
                val_loss = self.evaluate()
                last_val_loss = val_loss
                if val_loss < self.best_val_loss:
                    self.best_val_loss = val_loss
                    self.evals_without_improvement = 0
                    save_checkpoint(
                        self.checkpoint_dir / "best.pt",
                        self.model,
                        self.optimizer,
                        self.current_step,
                        self.config,
                        self.best_val_loss,
                    )
                else:
                    self.evals_without_improvement += 1

                save_checkpoint(
                    self.checkpoint_dir / "latest.pt",
                    self.model,
                    self.optimizer,
                    self.current_step,
                    self.config,
                    self.best_val_loss,
                )

            if should_log:
                lr = float(self.optimizer.param_groups[0]["lr"])
                avail_ram = get_available_ram_gb()
                entry = {
                    "step": self.current_step,
                    "train_loss": round(train_loss, 6),
                    "val_loss": round(val_loss, 6) if val_loss is not None else None,
                    "best_val_loss": round(self.best_val_loss, 6) if math.isfinite(self.best_val_loss) else None,
                    "grad_norm": round(grad_norm, 6),
                    "learning_rate": lr,
                    "elapsed_time_sec": elapsed,
                    "avail_ram_gb": avail_ram,
                }
                self._append_log(entry)

                if avail_ram is not None and avail_ram < MIN_SAFE_AVAIL_RAM_GB:
                    save_checkpoint(
                        self.checkpoint_dir / "latest.pt",
                        self.model,
                        self.optimizer,
                        self.current_step,
                        self.config,
                        self.best_val_loss,
                    )
                    raise MemoryError(
                        f"Available RAM ({avail_ram} GB) dropped below safe minimum ({MIN_SAFE_AVAIL_RAM_GB} GB) "
                        f"at step {self.current_step}; saved latest.pt and stopped safely."
                    )

            if (
                self.config.early_stopping_patience > 0
                and self.evals_without_improvement >= self.config.early_stopping_patience
            ):
                break

        return {
            "final_step": self.current_step,
            "last_train_loss": last_train_loss,
            "last_val_loss": last_val_loss,
            "best_val_loss": self.best_val_loss,
            "elapsed_time_sec": round(time.perf_counter() - start_time, 3),
        }
