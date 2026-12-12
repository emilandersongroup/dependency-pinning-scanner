FROM python:3.12.8-slim AS base
FROM base
RUN --mount=type=bind,from=registry.example.org:5000/tools:2.1.0,target=/tools ls /tools
