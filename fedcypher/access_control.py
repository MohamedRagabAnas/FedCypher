"""
A deliberately small model of Solid's Web Access Control (WAC) / Access
Control Policy (ACP) idea: access is granted per *resource* (here: a node,
identified by id, label, or both) to a specific *agent* identified by a
WebID string, or to the special agent "public" (comparable to WAC's
acl:agentClass acl:PublicOnly). There is no implicit access: a resource
with no matching Grant is unreadable by anyone but the owner.

This is intentionally not a full WAC/ACP implementation (no containers,
no inheritance, no acl:Read/Write/Append/Control mode distinctions beyond
read) -- it exists to make "explicit access, granted by the data owner"
a real, checked condition in the federated execution path, the same way
a Solid Pod server checks an ACL document before returning a resource to
an authenticated agent.
"""

from dataclasses import dataclass, field
from typing import Optional, List, Dict, Any, Set

PUBLIC = "public"  # stand-in for WAC's acl:agentClass acl:PublicOnly


@dataclass
class Grant:
    grantee: str                       # a WebID, or PUBLIC
    node_ids: Optional[Set[str]] = None    # None == "any node this grant's labels/props cover"
    labels: Optional[List[str]] = None     # None == "any label"

    def covers(self, node_id: str, labels: List[str]) -> bool:
        if self.node_ids is not None and node_id not in self.node_ids:
            return False
        if self.labels is not None and not any(l in labels for l in self.labels):
            return False
        return True


@dataclass
class AccessControlList:
    """The set of Grants a data owner has issued over their pod/shard."""
    owner: str
    grants: List[Grant] = field(default_factory=list)

    def grant(self, grantee: str, node_ids: Optional[Set[str]] = None,
              labels: Optional[List[str]] = None):
        self.grants.append(Grant(grantee=grantee, node_ids=node_ids, labels=labels))

    def can_read(self, requester: str, node_id: str, labels: List[str]) -> bool:
        if requester == self.owner:
            return True  # owners always see their own data
        for g in self.grants:
            if g.grantee in (requester, PUBLIC) and g.covers(node_id, labels):
                return True
        return False
