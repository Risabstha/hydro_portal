from django.core.management.base import BaseCommand     #

from delineation.utils import warmup_delineation_cache  #

##
class Command(BaseCommand):
    help = 'Preload delineation geodata caches to reduce first-request latency.'

    def add_arguments(self, parser):
        parser.add_argument(
            '--all-basins',
            action='store_true',
            help='Preload all basins that have both catchments and rivers shapefiles.',
        )
        parser.add_argument(
            '--basins',
            nargs='*',
            type=int,
            default=[45],
            help='Specific basin IDs to preload when --all-basins is not set.',
        )

    def handle(self, *args, **options):
        preload_all = bool(options['all_basins'])
        basins = options['basins'] or []

        self.stdout.write('Starting delineation warmup...')
        result = warmup_delineation_cache(preload_basins=basins, preload_all=preload_all)

        if result.get('success'):
            self.stdout.write(
                self.style.SUCCESS(
                    f"Warmup complete in {result['seconds']:.2f}s (loaded basins: {result['loaded_basins']})"
                )
            )
            return

        self.stdout.write(
            self.style.WARNING(
                f"Warmup failed in {result['seconds']:.2f}s: {result.get('error', 'unknown error')}"
            )
        )
##