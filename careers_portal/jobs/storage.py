from django.core.files.base import ContentFile
from django.core.files.storage import Storage
from django.db import IntegrityError
from django.utils.deconstruct import deconstructible


@deconstructible
class DatabaseStorage(Storage):

    def _model(self):
        from .models import StoredFile
        return StoredFile

    def _open(self, name, mode='rb'):
        if mode != 'rb':
            raise ValueError('DatabaseStorage supports read-only binary mode.')

        model = self._model()

        try:
            obj = model.objects.only('content').get(name=name)
        except model.DoesNotExist:
            raise FileNotFoundError(name) from None

        return ContentFile(bytes(obj.content), name=name)

    def _save(self, name, content):
        model = self._model()

        for attempt in range(10):
            available_name = self.get_available_name(name)

            content.seek(0)
            file_content = content.read()

            try:
                model.objects.create(
                    name=available_name,
                    content=file_content,
                )
                return available_name

            except IntegrityError:
                if not model.objects.filter(name=available_name).exists():
                    raise

        raise FileExistsError(
            f'Could not create a unique filename for: {name}'
        )

    def exists(self, name):
        return self._model().objects.filter(name=name).exists()

    def delete(self, name):
        self._model().objects.filter(name=name).delete()

    def size(self, name):
        model = self._model()

        try:
            content = model.objects.values_list(
                'content',
                flat=True,
            ).get(name=name)
        except model.DoesNotExist:
            raise FileNotFoundError(name) from None

        return len(content)
