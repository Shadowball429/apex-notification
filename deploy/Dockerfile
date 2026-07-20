# SAM CLI packaged in a container so you never install `sam` locally.
# The official SAM build image bundles the SAM CLI and Python 3.12, so both
# `sam build` (native, no container builds needed) and `sam deploy` run here.
FROM public.ecr.aws/sam/build-python3.12:latest

WORKDIR /work
ENTRYPOINT ["sam"]
CMD ["--help"]
