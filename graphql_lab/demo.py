"""Demo blog schema: User / Post / Comment over in-memory data.

``build_demo_schema()`` returns a fresh schema with fresh data on every
call, so mutations in one run never leak into the next.
"""
from __future__ import annotations

from .schema import ObjectType, Schema, arg, field


def _seed() -> dict:
    return {
        "users": {
            "1": {"id": "1", "name": "Rivaldy", "email": "rivaldy@example.com"},
            "2": {"id": "2", "name": "Eidel", "email": "eidel@example.com"},
        },
        "posts": {
            "10": {"id": "10", "title": "GraphQL from scratch",
                   "body": "Lexer, parser, executor — no libraries.",
                   "likes": 7, "author_id": "1"},
            "11": {"id": "11", "title": "Piezo tiles, revisited",
                   "body": "Harvesting footsteps with ESP32 + INA219.",
                   "likes": 3, "author_id": "1"},
            "12": {"id": "12", "title": "Notes on MQTT",
                   "body": "Topics, QoS, and retained messages.",
                   "likes": 5, "author_id": "2"},
        },
        "comments": [
            {"id": "100", "body": "Clean write-up!", "post_id": "10", "author_id": "2"},
            {"id": "101", "body": "Null propagation finally clicks.", "post_id": "10", "author_id": "1"},
            {"id": "102", "body": "Nice measurements.", "post_id": "11", "author_id": "2"},
        ],
        "next_post_id": 13,
    }


def build_demo_schema() -> Schema:
    db = _seed()

    def user_posts(parent, args, ctx):
        return [p for p in db["posts"].values() if p["author_id"] == parent["id"]]

    def post_author(parent, args, ctx):
        return db["users"].get(parent["author_id"])

    def post_comments(parent, args, ctx):
        return [c for c in db["comments"] if c["post_id"] == parent["id"]]

    def comment_author(parent, args, ctx):
        return db["users"].get(parent["author_id"])

    user_type = ObjectType("User", {
        "id": field("ID!"),
        "name": field("String!"),
        "email": field("String"),
        "posts": field("[Post!]!", resolver=user_posts),
    })
    post_type = ObjectType("Post", {
        "id": field("ID!"),
        "title": field("String!"),
        "body": field("String"),
        "likes": field("Int!"),
        "author": field("User!", resolver=post_author),
        "comments": field("[Comment!]!", resolver=post_comments),
    })
    comment_type = ObjectType("Comment", {
        "id": field("ID!"),
        "body": field("String!"),
        "author": field("User!", resolver=comment_author),
    })

    def resolve_user(parent, args, ctx):
        return db["users"].get(args["id"])

    def resolve_posts(parent, args, ctx):
        posts = list(db["posts"].values())
        if args.get("authorId"):
            posts = [p for p in posts if p["author_id"] == args["authorId"]]
        limit = args.get("limit")
        return posts[:limit] if limit is not None else posts

    def resolve_post(parent, args, ctx):
        return db["posts"].get(args["id"])

    def resolve_create_post(parent, args, ctx):
        if args["authorId"] not in db["users"]:
            raise ValueError(f"Author '{args['authorId']}' does not exist")
        post_id = str(db["next_post_id"])
        db["next_post_id"] += 1
        post = {"id": post_id, "title": args["title"], "body": args.get("body"),
                "likes": 0, "author_id": args["authorId"]}
        db["posts"][post_id] = post
        return post

    def resolve_like_post(parent, args, ctx):
        post = db["posts"].get(args["id"])
        if post is None:
            raise ValueError(f"Post '{args['id']}' does not exist")
        post["likes"] += 1
        return post

    query_type = ObjectType("Query", {
        "user": field("User", {"id": arg("ID!")}, resolve_user),
        "users": field("[User!]!", resolver=lambda p, a, c: list(db["users"].values())),
        "posts": field("[Post!]!",
                       {"limit": arg("Int", default=10), "authorId": arg("ID")},
                       resolve_posts),
        "post": field("Post", {"id": arg("ID!")}, resolve_post),
    })
    mutation_type = ObjectType("Mutation", {
        "createPost": field("Post",
                            {"authorId": arg("ID!"), "title": arg("String!"),
                             "body": arg("String")},
                            resolve_create_post),
        "likePost": field("Post", {"id": arg("ID!")}, resolve_like_post),
    })
    return Schema(query_type, mutation_type, types=[user_type, post_type, comment_type])


DEMO_QUERIES = [
    ("Anonymous shorthand + nested selection", "{ posts { id title likes author { name } } }", None),
    ("Alias + fragment + variable with default",
     "query Feed($limit: Int = 2) { feed: posts(limit: $limit) { ...PostBits } } "
     "fragment PostBits on Post { id title author { name } comments { body author { name } } }",
     None),
    ("Directive @include driven by a variable",
     "query($withEmail: Boolean!) { user(id: \"1\") { name email @include(if: $withEmail) } }",
     {"withEmail": True}),
    ("Mutation: createPost then read it back in the same schema",
     'mutation { createPost(authorId: "2", title: "Hello GraphQL", body: "First post via mutation") '
     "{ id title likes author { name } } }",
     None),
    ("Partial data: unknown post is null, sibling still resolves",
     '{ missing: post(id: "999") { title } present: post(id: "10") { title } }',
     None),
]
