FROM python:3.12 AS base
FROM base
RUN --mount=type=bind,from=registry.example.org:5000/tools:edge,target=/tools ls /tools
