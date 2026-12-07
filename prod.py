from __future__ import annotations

import random
from abc import ABC, abstractmethod
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Deque, Dict, List, Optional


class Quality(Enum):
	ACCEPTED = "Accepted"
	DEFECTIVE = "Defective"


@dataclass
class Component:
	serial: str
	component_type: str
	quality: Quality = Quality.ACCEPTED
	defect_reason: Optional[str] = None
	defect_time: Optional[str] = None


@dataclass
class PowerBank:
	serial: str
	components: Dict[str, Component]
	quality: Quality = Quality.ACCEPTED
	defect_reason: Optional[str] = None
	defect_time: Optional[str] = None


class Station(ABC):
	def __init__(self, name: str) -> None:
		self.name = name
		self.processed = 0
		self.rejected = 0

	@abstractmethod
	def process(self, item: object) -> object:
		raise NotImplementedError

	@staticmethod
	def mark_defective(item: object, reason: str) -> None:
		setattr(item, "quality", Quality.DEFECTIVE)
		setattr(item, "defect_reason", reason)
		setattr(item, "defect_time", datetime.now().astimezone().isoformat(timespec="seconds"))
		print("DEFECT {} | {} | {}".format(
			getattr(item, "serial"), getattr(item, "defect_time"), reason
		))


class ComponentMaker(Station):
	def __init__(self) -> None:
		super().__init__("Component Making")
		self.serial_number = 0

	def process(self, item: object) -> Component:
		self.serial_number += 1
		self.processed += 1
		component_type = str(item)
		return Component("{}-{:04d}".format(component_type.upper(), self.serial_number), component_type)


class QualityControl(Station):
	DEFECTS = {
		"cell": ("Open-circuit voltage below 3.50 V", "Internal resistance > 45 mOhm"),
		"nickel_strip": ("Surface oxidation on nickel tab", "Nickel strip width out of tolerance"),
		"bms": ("Overcurrent protection test failed", "BMS solder bridge detected"),
		"enclosure": ("Micro-crack along casing seam", "Enclosure dimensions out of tolerance"),
	}

	def __init__(self) -> None:
		super().__init__("Component Quality Control")

	def process(self, item: object) -> Component:
		component = item
		if not isinstance(component, Component):
			raise TypeError("QualityControl expects a Component")
		self.processed += 1
		if random.random() < 0.08:
			self.mark_defective(component, random.choice(self.DEFECTS[component.component_type]))
			self.rejected += 1
		return component


class AssemblyStation(Station):
	def __init__(self) -> None:
		super().__init__("Spot-Weld & Assembly")

	def process(self, item: object) -> PowerBank:
		components = item
		if not isinstance(components, dict):
			raise TypeError("AssemblyStation expects a component mapping")
		self.processed += 1
		bank = PowerBank("PB-{:04d}".format(self.processed), components)
		if random.random() < 0.04:
			self.mark_defective(bank, "Spot-weld cold joint")
			self.rejected += 1
		return bank


class FinalInspection(Station):
	def __init__(self) -> None:
		super().__init__("Final Inspection")

	def process(self, item: object) -> PowerBank:
		bank = item
		if not isinstance(bank, PowerBank):
			raise TypeError("FinalInspection expects a PowerBank")
		self.processed += 1
		if bank.quality is Quality.ACCEPTED and random.random() < 0.04:
			self.mark_defective(bank, "2A discharge load test failed")
			self.rejected += 1
		return bank


class Packaging(Station):
	def __init__(self) -> None:
		super().__init__("Packaging & Shipping")
		self.shipped: List[PowerBank] = []

	def process(self, item: object) -> PowerBank:
		bank = item
		if not isinstance(bank, PowerBank):
			raise TypeError("Packaging expects a PowerBank")
		self.processed += 1
		self.shipped.append(bank)
		print("SHIPPED {} | all four components passed inspection".format(bank.serial))
		return bank


class ProductionLine:
	COMPONENT_TYPES = ("cell", "nickel_strip", "bms", "enclosure")

	def __init__(self) -> None:
		self.maker = ComponentMaker()
		self.quality_control = QualityControl()
		self.assembly = AssemblyStation()
		self.final_inspection = FinalInspection()
		self.packaging = Packaging()
		self.bins: Dict[str, Deque[Component]] = {
			name: deque() for name in self.COMPONENT_TYPES
		}
		self.component_rejects = 0
		self.power_bank_rejects = 0

	def _fill_bins(self) -> None:
		for component_type in self.COMPONENT_TYPES:
			while not self.bins[component_type]:
				component = self.maker.process(component_type)
				inspected = self.quality_control.process(component)
				if inspected.quality is Quality.DEFECTIVE:
					self.component_rejects += 1
				else:
					self.bins[component_type].append(inspected)

	def run(self, target_shipped: int = 5) -> List[PowerBank]:
		while len(self.packaging.shipped) < target_shipped:
			self._fill_bins()
			components = {name: self.bins[name].popleft() for name in self.COMPONENT_TYPES}
			bank = self.assembly.process(components)
			bank = self.final_inspection.process(bank)
			if bank.quality is Quality.DEFECTIVE:
				self.power_bank_rejects += 1
				continue
			self.packaging.process(bank)
		self.print_summary()
		return self.packaging.shipped

	def print_summary(self) -> None:
		print("\n=== Lithium-Ion Power Bank Production Summary ===")
		print("Shipped power banks: {}".format(len(self.packaging.shipped)))
		print("Components made: {}".format(self.maker.processed))
		print("Component rejects: {}".format(self.component_rejects))
		print("Power-bank rejects: {}".format(self.power_bank_rejects))
		print("\nStation                 Processed  Rejected")
		print("{:<24} {:>9}  {:>8}".format(self.maker.name, self.maker.processed, 0))
		for station in (self.quality_control, self.assembly, self.final_inspection, self.packaging):
			print("{:<24} {:>9}  {:>8}".format(station.name, station.processed, station.rejected))


if __name__ == "__main__":
	random.seed(42)
	ProductionLine().run(target_shipped=5)