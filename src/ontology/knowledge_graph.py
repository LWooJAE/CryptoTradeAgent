import json
import os
from rdflib import Graph, Literal, Namespace, URIRef
from rdflib.namespace import RDF, RDFS

# Define namespaces for our trading ontology
TRADE = Namespace("http://www.example.com/ontologies/trade#")
CRYPTO = Namespace("http://www.example.com/ontologies/crypto#")

# Location of the trade history file
TRADE_HISTORY_FILE = "trade_history.json"


class KnowledgeGraph:
    """Manages the trading knowledge graph."""

    def __init__(self, load_path=None):
        """
        Initializes the KnowledgeGraph.

        Args:
            load_path (str, optional): Path to load a pre-existing graph from. Defaults to None.
        """
        self.graph = Graph()
        if load_path and os.path.exists(load_path):
            self.graph.parse(load_path, format="turtle")
        else:
            self._bind_namespaces()
            self._define_schema()

    def _bind_namespaces(self):
        """Binds the namespaces to the graph."""
        self.graph.bind("trade", TRADE)
        self.graph.bind("crypto", CRYPTO)
        self.graph.bind("rdf", RDF)
        self.graph.bind("rdfs", RDFS)

    def _define_schema(self):
        """Defines the basic classes and properties of our ontology."""
        # --- Classes ---
        self.graph.add((TRADE.Trade, RDF.type, RDFS.Class))
        self.graph.add((TRADE.Trade, RDFS.label, Literal("Trade")))
        self.graph.add((TRADE.Trade, RDFS.comment, Literal("Represents a single buy or sell transaction.")))

        self.graph.add((CRYPTO.Asset, RDF.type, RDFS.Class))
        self.graph.add((CRYPTO.Asset, RDFS.label, Literal("Crypto Asset")))
        self.graph.add((CRYPTO.Asset, RDFS.comment, Literal("Represents a cryptocurrency asset.")))

        # --- Properties ---
        # Relationships between instances
        self.graph.add((TRADE.involvesAsset, RDF.type, RDF.Property))
        self.graph.add((TRADE.involvesAsset, RDFS.label, Literal("involves asset")))
        self.graph.add((TRADE.involvesAsset, RDFS.domain, TRADE.Trade))
        self.graph.add((TRADE.involvesAsset, RDFS.range, CRYPTO.Asset))

        # Data properties of a Trade
        self.graph.add((TRADE.hasStatus, RDF.type, RDF.Property))
        self.graph.add((TRADE.hasStatus, RDFS.label, Literal("has status")))
        self.graph.add((TRADE.hasStatus, RDFS.domain, TRADE.Trade))

        self.graph.add((TRADE.hasEntryPrice, RDF.type, RDF.Property))
        self.graph.add((TRADE.hasEntryPrice, RDFS.label, Literal("has entry price")))
        self.graph.add((TRADE.hasEntryPrice, RDFS.domain, TRADE.Trade))

        self.graph.add((TRADE.hasProfitLoss, RDF.type, RDF.Property))
        self.graph.add((TRADE.hasProfitLoss, RDFS.label, Literal("has profit/loss")))
        self.graph.add((TRADE.hasProfitLoss, RDFS.domain, TRADE.Trade))


    def build_from_trade_history(self):
        """Populates the graph from the trade_history.json file."""
        if not os.path.exists(TRADE_HISTORY_FILE):
            print(f"Warning: {TRADE_HISTORY_FILE} not found. Cannot build graph.")
            return

        with open(TRADE_HISTORY_FILE, "r") as f:
            try:
                history = json.load(f)
            except json.JSONDecodeError:
                print(f"Warning: Could not decode JSON from {TRADE_HISTORY_FILE}.")
                return
        
        for trade_data in history:
            trade_id = trade_data.get("trade_id")
            symbol = trade_data.get("symbol")
            if not trade_id or not symbol:
                continue

            # Create URIs for the trade and asset
            trade_uri = TRADE[trade_id]
            asset_uri = CRYPTO[symbol]

            # Add the trade instance
            self.graph.add((trade_uri, RDF.type, TRADE.Trade))
            self.graph.add((trade_uri, RDFS.label, Literal(f"Trade {trade_id} for {symbol}")))

            # Add the asset instance
            self.graph.add((asset_uri, RDF.type, CRYPTO.Asset))
            self.graph.add((asset_uri, RDFS.label, Literal(f"Asset {symbol}")))

            # Link the trade to the asset
            self.graph.add((trade_uri, TRADE.involvesAsset, asset_uri))

            # Add data properties for the trade
            if "status" in trade_data:
                self.graph.add((trade_uri, TRADE.hasStatus, Literal(trade_data["status"])))
            if "entry_price" in trade_data:
                self.graph.add((trade_uri, TRADE.hasEntryPrice, Literal(trade_data["entry_price"])))
            if "profit_loss" in trade_data:
                self.graph.add((trade_uri, TRADE.hasProfitLoss, Literal(trade_data["profit_loss"])))
        
        print(f"Knowledge graph built successfully with {len(history)} trades.")

    def save_graph(self, save_path="trading_knowledge_graph.ttl"):
        """Saves the graph to a file in Turtle format."""
        self.graph.serialize(destination=save_path, format="turtle")
        print(f"Graph saved to {save_path}")

    def print_graph(self):
        """Prints the graph in a readable Turtle format."""
        print("--- Knowledge Graph Content ---")
        print(self.graph.serialize(format="turtle"))
        print("-----------------------------")


if __name__ == "__main__":
    # --- DEMONSTRATION SCRIPT ---
    # 1. Create a knowledge graph instance
    kg = KnowledgeGraph()

    # 2. Build the graph from existing trade history
    kg.build_from_trade_history()

    # 3. Print the graph to the console
    kg.print_graph()

    # 4. Save the graph to a file
    kg.save_graph()
